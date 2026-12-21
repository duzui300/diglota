import { $, $$, syncToggleGroup } from './dom.js';
import { api, invalidateGlossary } from './api.js';
import { activeReadingAids, hydrateLanguage, syncLanguageLabels } from './language.js';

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
  if (readingMode !== lastAppliedReadingMode) {
    lastAppliedReadingMode = readingMode;
    if (typeof window !== 'undefined' && typeof CustomEvent !== 'undefined') {
      window.dispatchEvent(new CustomEvent('diglota:reading-mode-changed', { detail: { readingMode } }));
    }
  }
  syncToggleGroup($$('.theme-switch button'), (b) => b.dataset.themeSet === theme);
  syncToggleGroup($$('#seg-reading-mode [data-reading-mode]'), (btn) => btn.dataset.readingMode === readingMode);
  const glossSeg = $('#seg-gloss-mode');
  const glossDisabled = readingMode === 'target';
  if (glossSeg) {
    glossSeg.classList.toggle('is-disabled', glossDisabled);
    glossSeg.setAttribute('aria-disabled', String(glossDisabled));
  }
  const glossBtns = $$('#seg-gloss-mode [data-gloss-mode]');
  syncToggleGroup(glossBtns, (btn) => btn.dataset.glossMode === glossMode);
  glossBtns.forEach((btn) => {
    btn.disabled = glossDisabled;
  });

  // Reading aids (capability-driven per language)
  document.body.classList.remove(
    'aid-furigana-adaptive', 'aid-furigana-all', 'aid-furigana-off',
    'aid-hanja-all', 'aid-hanja-off',
    'aid-ipa-on', 'has-ruby-active',
  );
  let rubyActive = false;
  for (const aid of activeReadingAids()) {
    const mode = getReadingAidMode(aid);
    if (aid.id === 'furigana') {
      document.body.classList.add(`aid-furigana-${mode}`);
      if (mode !== 'off') rubyActive = true;
    } else if (aid.id === 'hanja') {
      document.body.classList.add(`aid-hanja-${mode}`);
      if (mode !== 'off') rubyActive = true;
    } else if (aid.id === 'ipa') {
      document.body.classList.toggle('aid-ipa-on', mode === 'on');
    }
    const segBtns = $$(`#reader-aids [data-aid-id="${aid.id}"][data-aid-lang="${aid.lang}"][data-aid-mode]`);
    if (segBtns.length) {
      syncToggleGroup(segBtns, (btn) => btn.dataset.aidMode === mode);
    }
    const toggleBtn = $(`#reader-aids [data-aid-toggle="${aid.id}"][data-aid-lang="${aid.lang}"]`);
    if (toggleBtn) {
      const on = mode === 'on';
      toggleBtn.classList.toggle('active', on);
      toggleBtn.setAttribute('aria-pressed', String(on));
    }
  }
  document.body.classList.toggle('has-ruby-active', rubyActive);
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
      const due = Number(status.due || 0);
      const newReady = Number(status.new_ready || 0);
      const reviewable = due + newReady;
      pill.hidden = !reviewable;
      pill.textContent = reviewable;
      if (due && newReady) {
        pill.title = `${due} due, ${newReady} new`;
      } else if (newReady) {
        pill.title = `${newReady} new ready to review`;
      } else if (due) {
        pill.title = `${due} due for review`;
      } else {
        pill.title = '';
      }
    }
    const subDue = $('#sub-tab-due-count');
    if (subDue) {
      subDue.hidden = !reviewable;
      subDue.textContent = reviewable;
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
  $$('.tabs a').forEach((a) => {
    const active = a.dataset.tab === name;
    a.classList.toggle('active', active);
    if (active) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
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

/**
 * Canonical theme constants and DOM attribute helpers shared across
 * the web UI and browser extension.
 */

export const THEMES = Object.freeze(['paper', 'sepia', 'night']);
export const VALID_THEMES = new Set(THEMES);
export const THEME_LABELS = Object.freeze({
  paper: 'Paper',
  sepia: 'Sepia',
  night: 'Night',
});
export const THEME_STORAGE_KEY = 'diglota.theme';

export function isValidTheme(theme) {
  return VALID_THEMES.has(theme);
}

export function normalizeTheme(theme, fallback = 'paper') {
  if (VALID_THEMES.has(theme)) return theme;
  return VALID_THEMES.has(fallback) ? fallback : 'paper';
}

export function resolveTheme(storedTheme, win = typeof window !== 'undefined' ? window : null) {
  if (VALID_THEMES.has(storedTheme)) return storedTheme;
  if (win && typeof win.matchMedia === 'function' && win.matchMedia('(prefers-color-scheme: dark)').matches) {
    return 'night';
  }
  return 'paper';
}

export function nextTheme(currentTheme) {
  const current = normalizeTheme(currentTheme);
  return THEMES[(THEMES.indexOf(current) + 1) % THEMES.length];
}

export function applyThemeToDocument(theme, doc = typeof document !== 'undefined' ? document : null) {
  const normalized = normalizeTheme(theme);
  if (doc && doc.documentElement && doc.documentElement.dataset) {
    doc.documentElement.dataset.theme = normalized;
  }
  return normalized;
}

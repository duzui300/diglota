import { escapeHtml } from './dom.js';

const LATIN_SCRIPT_RE = /\p{Script=Latin}/u;

export const targetCode = (pair) => pair?.target?.code || 'es';
export const baseCode = (pair) => pair?.base?.code || 'en';
export const targetName = (pair) => pair?.target?.name || 'Spanish';
export const baseName = (pair) => pair?.base?.name || 'English';
export const targetDirection = (pair) => (pair?.target?.direction === 'rtl' ? 'rtl' : 'ltr');
export const baseDirection = (pair) => (pair?.base?.direction === 'rtl' ? 'rtl' : 'ltr');

export const minWordLength = (pair) => {
  const n = Number(pair?.target?.min_word_length);
  return Number.isFinite(n) && n >= 1 ? n : 2;
};

export const minStemLength = (pair) => {
  const n = Number(pair?.target?.min_stem_length);
  return Number.isFinite(n) && n >= 1 ? n : 3;
};

export const minSourceLength = (pair) => {
  const n = Number(pair?.target?.min_source_length);
  return Number.isFinite(n) && n >= 1 ? n : (minStemLength(pair) + 1);
};

export function isTargetLang(lang, pair) {
  return String(lang || '') === targetCode(pair);
}

export function ttsProfile(role, pair) {
  if (!pair || typeof pair !== 'object') return {};
  return (role === 'base' || role === baseCode(pair)) ? pair.base : pair.target;
}

export function isWordSpaced(role = 'target', pair) {
  return ttsProfile(role, pair)?.word_spaced !== false;
}

export function targetDirAttr(pair) {
  return targetDirection(pair) === 'rtl' ? ' dir="rtl"' : '';
}

export function proseDirection(readingMode = 'bilingual', pair) {
  if (baseDirection(pair) === 'rtl') return 'rtl';
  if (readingMode === 'target' && targetDirection(pair) === 'rtl') return 'rtl';
  return 'ltr';
}

export const targetLangAttr = (pair) => `lang="${escapeHtml(targetCode(pair))}"`;
export const baseLangAttr = (pair) => `lang="${escapeHtml(baseCode(pair))}"`;
export const targetTextAttrs = (pair) => `lang="${escapeHtml(targetCode(pair))}" dir="${targetDirection(pair)}"`;
export const baseTextAttrs = (pair) => `lang="${escapeHtml(baseCode(pair))}" dir="${baseDirection(pair)}"`;
export const contextTextAttrs = () => 'dir="auto"';

export function setContextTextAttrs(el) {
  if (el && typeof el.setAttribute === 'function') {
    el.setAttribute('dir', 'auto');
    if (typeof el.removeAttribute === 'function') {
      el.removeAttribute('lang');
    }
  }
  return el;
}

export function wrapBdi(content, { attrs = '', escaped = false } = {}) {
  const body = escaped ? String(content ?? '') : escapeHtml(content);
  return `<bdi${attrs ? ` ${attrs}` : ''}>${body}</bdi>`;
}

export function readingTextAttrs(readingText = '', pair) {
  const text = String(readingText ?? '');
  if (targetDirection(pair) === 'rtl' && (!text || LATIN_SCRIPT_RE.test(text))) {
    return `lang="${escapeHtml(targetCode(pair))}-Latn" dir="ltr"`;
  }
  return targetTextAttrs(pair);
}

export function setTargetLang(el, pair) {
  if (el && typeof el.setAttribute === 'function') {
    el.setAttribute('lang', targetCode(pair));
    el.setAttribute('dir', targetDirection(pair));
  }
  return el;
}

export const setTargetTextAttrs = setTargetLang;

export function accentChars(pair) {
  const raw = String((pair && pair.target && pair.target.accent_chars) || '');
  if (!raw) return [];
  const chars = [...raw];
  const lowerSet = new Set(chars.filter((c) => c === c.toLowerCase() && c !== c.toUpperCase()));
  const seen = new Set();
  const out = [];
  for (const ch of chars) {
    if (ch !== ch.toLowerCase() && lowerSet.has(ch.toLowerCase())) continue;
    if (seen.has(ch)) continue;
    seen.add(ch);
    out.push(ch);
  }
  return out;
}

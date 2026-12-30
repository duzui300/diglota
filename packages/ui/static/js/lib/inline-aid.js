/**
 * Shared inline reading-aid helpers (e.g. Arabic tashkeel, Hebrew niqqud).
 *
 * Emits dual `.aid-inline-full` / `.aid-inline-bare` spans without
 * `aria-hidden="true"` on `.aid-inline-bare` so interactive buttons keep a
 * programmatic accessible name when CSS hides `.aid-inline-full` (WCAG 4.1.2).
 */

import { escapeHtml } from './dom.js';
import { compileReadingAidRegex } from './language-reading-aids.js';
import {
  activeReadingAids,
  getCatalogVersion,
  getLanguagePair,
  resolveReadingAidMeta,
} from './language-state.js';

const inlineStripCache = new Map();
const inlineAidByPair = new WeakMap();
let defaultInlineAidVersion = -1;
let defaultInlineAidPair = null;
let defaultInlineAidValue = undefined;

function inlineStripRegexForAid(aid) {
  const aidId = String(aid?.id || '').trim().toLowerCase();
  const pattern = typeof aid?.strip_pattern === 'string' ? aid.strip_pattern.trim() : '';
  if (!pattern) return null;
  const cacheKey = `${aidId}:${pattern}`;
  if (inlineStripCache.has(cacheKey)) return inlineStripCache.get(cacheKey);
  const compiled = compileReadingAidRegex(pattern, 'gu');
  inlineStripCache.set(cacheKey, compiled);
  return compiled;
}

export function stripInlineAid(text, patternOrAid) {
  const raw = String(text ?? '');
  if (!raw) return raw;
  const re = typeof patternOrAid === 'string'
    ? compileReadingAidRegex(patternOrAid, 'gu')
    : inlineStripRegexForAid(patternOrAid);
  if (!re) return raw;
  re.lastIndex = 0;
  return raw.replace(re, '');
}

function freezeInlineAid(aid) {
  if (!aid) return null;
  if (Array.isArray(aid.modes)) Object.freeze(aid.modes);
  return Object.freeze(aid);
}

function computeActiveInlineStripAid(pair) {
  for (const rawAid of activeReadingAids(pair)) {
    const aid = resolveReadingAidMeta(rawAid, rawAid.role, rawAid.lang);
    if (aid && aid.kind === 'inline' && aid.role !== 'base' && inlineStripRegexForAid(aid)) {
      return freezeInlineAid(aid);
    }
  }
  return null;
}

export function activeInlineStripAid(pair = null) {
  const version = getCatalogVersion();
  const active = getLanguagePair();
  const resolved = pair || active;
  if (!resolved || typeof resolved !== 'object') {
    return computeActiveInlineStripAid(undefined);
  }
  if (resolved === active) {
    if (
      defaultInlineAidVersion === version
      && defaultInlineAidPair === active
      && defaultInlineAidValue !== undefined
    ) {
      return defaultInlineAidValue;
    }
    const value = computeActiveInlineStripAid(active);
    defaultInlineAidVersion = version;
    defaultInlineAidPair = active;
    defaultInlineAidValue = value;
    return value;
  }
  const cached = inlineAidByPair.get(resolved);
  if (cached && cached.version === version) {
    return cached.value;
  }
  const value = computeActiveInlineStripAid(resolved);
  inlineAidByPair.set(resolved, { version, value });
  return value;
}

export function buildInlineAidData(text, pair = null) {
  const surface = String(text ?? '');
  if (!surface) return null;
  const aid = activeInlineStripAid(pair);
  if (!aid) return null;
  const stripped = stripInlineAid(surface, aid);
  if (!stripped || stripped === surface) return null;
  const aidId = escapeHtml(aid.id);
  const escapedSurface = escapeHtml(surface);
  const escapedStripped = escapeHtml(stripped);
  return {
    aid,
    aidId,
    surface,
    stripped,
    attrs: ` data-aid-kind="${aidId}" data-vocalized="${escapedSurface}" data-stripped="${escapedStripped}"`,
    innerHtml: `<span class="aid-inline-full">${escapedSurface}</span><span class="aid-inline-bare">${escapedStripped}</span>`,
  };
}

export function renderInlineAidHtml(text, pair = null) {
  const surface = String(text ?? '');
  const data = buildInlineAidData(surface, pair);
  if (!data) return escapeHtml(surface);
  return `<span class="aid-inline aid-${data.aidId}"${data.attrs}>${data.innerHtml}</span>`;
}

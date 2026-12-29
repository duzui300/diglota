/**
 * Shared inline reading-aid helpers (e.g. Arabic tashkeel, Hebrew niqqud).
 *
 * Emits dual `.aid-inline-full` / `.aid-inline-bare` spans without
 * `aria-hidden="true"` on `.aid-inline-bare` so interactive buttons keep a
 * programmatic accessible name when CSS hides `.aid-inline-full` (WCAG 4.1.2).
 */

import { escapeHtml } from './dom.js';
import { compileReadingAidRegex } from './language-reading-aids.js';
import { activeReadingAids, resolveReadingAidMeta } from './language-state.js';

const inlineStripCache = new Map();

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

export function activeInlineStripAid(pair = null) {
  for (const rawAid of activeReadingAids(pair || undefined)) {
    const aid = resolveReadingAidMeta(rawAid, rawAid.role, rawAid.lang);
    if (aid && aid.kind === 'inline' && aid.role !== 'base' && inlineStripRegexForAid(aid)) {
      return aid;
    }
  }
  return null;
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

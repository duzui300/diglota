/**
 * Lightweight inline and block Markdown rendering for tutor notes and examples.
 */

import { escapeHtml } from './dom.js';
import {
  activeReadingAids,
  getLanguagePair,
  isRegisteredReadingAid,
  registeredReadingAids,
  resolveLanguagePair,
  resolveReadingAidMeta,
} from './language.js';
import { compileReadingAidRegex } from './language-reading-aids.js';
import { activeInlineStripAid, renderInlineAidHtml, stripInlineAid } from './inline-aid.js';

const LATIN_RE = /\p{Script=Latin}/u;
const HTML_ENTITY_DECODE = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#39;': "'",
};
const HTML_ENTITY_RE = /&(?:amp|lt|gt|quot|#39);/g;
const INLINE_HTML_TOKEN_RE = /(<ruby\b[^>]*>[\s\S]*?<\/ruby>|<span\b[^>]*class="[^"]*\baid-inline\b[^"]*"[^>]*>[\s\S]*?<\/span>|<[^>]+>)/g;

function unescapeHtmlEntities(text) {
  return String(text ?? '').replace(HTML_ENTITY_RE, (entity) => HTML_ENTITY_DECODE[entity] || entity);
}

function wrapMarkdownInlineAids(html, options) {
  const { pair } = parseMarkdownAidOptions(options);
  const aid = activeInlineStripAid(pair);
  if (!aid || !html) return html;
  return html.split(INLINE_HTML_TOKEN_RE).map((segment, index) => {
    if (!segment || index % 2 === 1) return segment;
    if (stripInlineAid(segment, aid) === segment) return segment;
    return renderInlineAidHtml(unescapeHtmlEntities(segment), pair);
  }).join('');
}

function isKnownAidId(value) {
  const key = String(value || '').trim().toLowerCase();
  if (!key) return false;
  return key === 'ruby' || isRegisteredReadingAid(key);
}

function parseMarkdownAidOptions(options) {
  if (!options) return { pair: null, aidKind: '' };
  if (typeof options === 'string') {
    const trimmed = options.trim().toLowerCase();
    if (isKnownAidId(trimmed)) return { pair: null, aidKind: trimmed };
    const resolved = resolveLanguagePair(trimmed, { fallback: null });
    if (resolved) return { pair: resolved, aidKind: '' };
    if (/^[a-z][a-z0-9_]*$/.test(trimmed) && !trimmed.includes('-')) {
      return { pair: null, aidKind: trimmed };
    }
    return { pair: null, aidKind: '' };
  }
  if (typeof options === 'object') {
    if (options.base && options.target) {
      return { pair: options, aidKind: '' };
    }
    const explicitKind = typeof options.aidKind === 'string'
      ? options.aidKind.trim().toLowerCase()
      : '';
    const rawPair = options.pair ?? null;
    const resolvedPair = rawPair ? resolveLanguagePair(rawPair, { fallback: null }) : null;
    return { pair: resolvedPair, aidKind: explicitKind };
  }
  return { pair: null, aidKind: '' };
}

function scoreRubyAidMatch(rawAid, baseText, aidText) {
  const aid = resolveReadingAidMeta(rawAid, rawAid?.role, rawAid?.lang);
  const aidRe = compileReadingAidRegex(aid?.aid_script_pattern);
  const baseRe = compileReadingAidRegex(aid?.base_script_pattern);
  const aidMatches = aidRe ? aidRe.test(aidText) : false;
  const baseMatches = baseRe ? baseRe.test(baseText) : false;
  if (aidRe && baseRe) return aidMatches && baseMatches ? 2 : 0;
  if (aidRe) return aidMatches ? 1 : 0;
  if (baseRe) return baseMatches ? 1 : 0;
  return 0;
}

export function resolveRubyAidKind(baseText, aidText, options = null) {
  const { pair, aidKind } = parseMarkdownAidOptions(options);
  if (aidKind) return aidKind;
  const pairRubyAids = pair
    ? activeReadingAids(pair).filter((a) => a.kind === 'ruby')
    : [];
  const uniquePairIds = [...new Set(pairRubyAids.map((a) => a.id))];
  if (uniquePairIds.length === 1) return uniquePairIds[0];

  const base = String(baseText || '');
  const aid = String(aidText || '');
  const candidates = pairRubyAids.length
    ? pairRubyAids
    : registeredReadingAids({ kinds: ['ruby'] });

  let bestId = '';
  let bestScore = 0;
  for (const candidate of candidates) {
    const score = scoreRubyAidMatch(candidate, base, aid);
    if (score > bestScore) {
      bestScore = score;
      bestId = candidate.id;
    }
  }
  return bestId || uniquePairIds[0] || 'ruby';
}

export function resolveReadingAidKind(readingText, pair = null) {
  const resolvedPair = pair ? resolveLanguagePair(pair, { fallback: null }) : getLanguagePair();
  const activeAids = (resolvedPair ? activeReadingAids(resolvedPair) : [])
    .map((a) => resolveReadingAidMeta(a, a.role, a.lang))
    .filter(Boolean);
  const targetReadingAid = activeAids.find(
    (a) => (a.kind === 'ruby' || a.kind === 'inline')
      && a.role !== 'base'
      && (a.card_field || 'reading') === 'reading',
  );
  if (targetReadingAid) return targetReadingAid.id;

  const text = String(readingText || '');
  if (!text) return 'ruby';

  const isLatin = LATIN_RE.test(text);
  const candidates = activeAids.length
    ? activeAids
    : registeredReadingAids({ kinds: ['ruby', 'inline'] })
      .map((a) => resolveReadingAidMeta(a))
      .filter(Boolean);
  for (const candidate of candidates) {
    if ((candidate.card_field || 'reading') !== 'reading') continue;
    const aidRe = compileReadingAidRegex(candidate.aid_script_pattern);
    if (!aidRe || !aidRe.test(text)) continue;
    if (isLatin && !activeAids.some((a) => a.id === candidate.id)) continue;
    return candidate.id;
  }
  if (isLatin) return 'reading';
  return 'ruby';
}

/* The corpus and the tutor both write light markdown inside prose -- grammar
   notes quote **será** and *volverse*, vocabulary examples quote the lesson.
   Escape first, then re-introduce only the inline tags we intend, so article
   text can never inject markup. */
export function mdInline(text, options = null) {
  const rendered = escapeHtml(text)
    .replace(/\{([^{}|\n]+)\|([^{}|\n]+)\}/g, (_, base, aid) => {
      const b = base.trim();
      const a = aid.trim();
      if (!b) return '';
      if (!a) return b;
      const aidKind = resolveRubyAidKind(b, a, options);
      return `<ruby class="aid-${escapeHtml(aidKind)}">${b}<rp>(</rp><rt class="reading-aid">${a}</rt><rp>)</rp></ruby>`;
    })
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');
  return wrapMarkdownInlineAids(rendered, options);
}

/* Explanations come back as a handful of `- **Label:** text` lines. Rendered as
   plain text the dashes read as punctuation soup in a narrow panel, so leading
   bullets become actual list rows. */
export function mdBlock(text, options = null) {
  return String(text || '').split(/\n+/).map((line) => {
    const trimmed = line.trim();
    if (!trimmed) return '';
    const bullet = trimmed.match(/^[-*]\s+(.*)$/);
    return bullet
      ? `<div class="li">${mdInline(bullet[1], options)}</div>`
      : `<div>${mdInline(trimmed, options)}</div>`;
  }).join('');
}

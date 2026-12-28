/**
 * Lightweight inline and block Markdown rendering for tutor notes and examples.
 */

import { escapeHtml } from './dom.js';
import {
  activeReadingAids,
  getLanguagePair,
  isRegisteredReadingAid,
  resolveLanguagePair,
} from './language.js';

const KANA_RE = /[\u3040-\u309f\u30a0-\u30ff]/;
const HANGUL_RE = /[\uac00-\ud7a3\u1100-\u11ff\u3130-\u318f]/;
const CJK_IDEOGRAPH_RE = /[\u4e00-\u9fff\u3400-\u4dbf]/;
const LATIN_RE = /\p{Script=Latin}/u;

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

export function resolveRubyAidKind(baseText, aidText, options = null) {
  const { pair, aidKind } = parseMarkdownAidOptions(options);
  if (aidKind) return aidKind;
  const rubyIds = pair
    ? [...new Set(activeReadingAids(pair).filter((a) => a.kind === 'ruby').map((a) => a.id))]
    : [];
  if (rubyIds.length === 1) return rubyIds[0];

  const base = String(baseText || '');
  const aid = String(aidText || '');
  if (KANA_RE.test(aid) && (!rubyIds.length || rubyIds.includes('furigana'))) return 'furigana';
  if (HANGUL_RE.test(base) && CJK_IDEOGRAPH_RE.test(aid) && (!rubyIds.length || rubyIds.includes('hanja'))) {
    return 'hanja';
  }
  if (LATIN_RE.test(aid) && (rubyIds.includes('pinyin') || (!rubyIds.length && CJK_IDEOGRAPH_RE.test(base)))) {
    return 'pinyin';
  }
  return rubyIds[0] || 'ruby';
}

export function resolveReadingAidKind(readingText, pair = null) {
  const resolvedPair = pair ? resolveLanguagePair(pair, { fallback: null }) : getLanguagePair();
  const activeAids = resolvedPair ? activeReadingAids(resolvedPair) : [];
  const targetReadingAid = activeAids.find(
    (a) => (a.kind === 'ruby' || a.kind === 'inline') && a.role !== 'base' && a.id !== 'hanja',
  );
  if (targetReadingAid) return targetReadingAid.id;

  const text = String(readingText || '');
  if (KANA_RE.test(text)) return 'furigana';
  if (LATIN_RE.test(text)) {
    const targetScript = String(resolvedPair?.target?.script || '').toLowerCase();
    const targetCode = String(resolvedPair?.target?.code || '').toLowerCase();
    if (
      activeAids.some((a) => a.id === 'pinyin')
      || targetScript === 'cjk'
      || targetCode === 'zh'
    ) {
      return 'pinyin';
    }
    return 'reading';
  }
  return 'ruby';
}

/* The corpus and the tutor both write light markdown inside prose -- grammar
   notes quote **será** and *volverse*, vocabulary examples quote the lesson.
   Escape first, then re-introduce only the inline tags we intend, so article
   text can never inject markup. */
export function mdInline(text, options = null) {
  return escapeHtml(text)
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

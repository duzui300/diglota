/**
 * Lightweight inline and block Markdown rendering for tutor notes and examples.
 */

import { escapeHtml } from './dom.js';

/* The corpus and the tutor both write light markdown inside prose -- grammar
   notes quote **será** and *volverse*, vocabulary examples quote the lesson.
   Escape first, then re-introduce only the inline tags we intend, so article
   text can never inject markup. */
export function mdInline(text) {
  return escapeHtml(text)
    .replace(/\{([^{}|\n]+)\|([^{}|\n]+)\}/g, (_, base, aid) => {
      const b = base.trim();
      const a = aid.trim();
      if (!b) return '';
      if (!a) return b;
      return `<ruby>${b}<rp>(</rp><rt class="reading-aid">${a}</rt><rp>)</rp></ruby>`;
    })
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');
}

/* Explanations come back as a handful of `- **Label:** text` lines. Rendered as
   plain text the dashes read as punctuation soup in a narrow panel, so leading
   bullets become actual list rows. */
export function mdBlock(text) {
  return String(text || '').split(/\n+/).map((line) => {
    const trimmed = line.trim();
    if (!trimmed) return '';
    const bullet = trimmed.match(/^[-*]\s+(.*)$/);
    return bullet ? `<div class="li">${mdInline(bullet[1])}</div>` : `<div>${mdInline(trimmed)}</div>`;
  }).join('');
}

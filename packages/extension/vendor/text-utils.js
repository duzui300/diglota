/**
 * Canonical pure text helpers shared by the web UI and browser extension.
 */

const CJK_HANGUL_CHAR_RE = /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]/g;

/**
 * Normalize a BCP-47 language tag (e.g. "es-MX", "pt_BR") to its lowercase
 * primary language subtag (e.g. "es", "pt").
 */
export function primaryLangSubtag(tag) {
  const cleaned = String(tag || '').trim().toLowerCase().replace(/_/g, '-');
  return cleaned ? cleaned.split('-')[0] : '';
}

/**
 * Estimate word count for a user text selection across spaced scripts and
 * unspaced CJK/Hangul prose.
 */
export function countSelectionWords(text) {
  const trimmed = String(text || '').trim();
  if (!trimmed) return 0;
  const spaced = trimmed.split(/\s+/).filter(Boolean);
  if (spaced.length === 1 && spaced[0].length >= 1000) {
    return Math.floor(spaced[0].length / 5);
  }
  const cjk = (trimmed.match(CJK_HANGUL_CHAR_RE) || []).length;
  return Math.max(spaced.length, Math.floor(cjk / 2));
}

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

/**
 * Find a language pair whose base language matches a detected article language
 * when it differs from the active pair's base language. Prefers keeping the
 * current target language when multiple pairs share the detected base language.
 */
export function findMatchingLanguagePair(detectedLang, activeBaseCode, activeTargetCode, pairs = []) {
  const detectedSubtag = primaryLangSubtag(detectedLang);
  const activeBaseSubtag = primaryLangSubtag(activeBaseCode);
  if (!detectedSubtag || !activeBaseSubtag || detectedSubtag === activeBaseSubtag) {
    return null;
  }
  const list = Array.isArray(pairs) ? pairs : [];
  const activeTargetSubtag = primaryLangSubtag(activeTargetCode);
  if (activeTargetSubtag) {
    const sameTarget = list.find(
      (p) => p
        && primaryLangSubtag(p.base?.code || p.base_code) === detectedSubtag
        && primaryLangSubtag(p.target?.code || p.target_code) === activeTargetSubtag,
    );
    if (sameTarget) return sameTarget;
  }
  return list.find((p) => p && primaryLangSubtag(p.base?.code || p.base_code) === detectedSubtag) || null;
}

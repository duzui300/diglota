/**
 * Canonical pure text helpers shared by the web UI and browser extension.
 */

const UNSPACED_SCRIPT_CHAR_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Thai}\p{Script=Lao}\p{Script=Khmer}\p{Script=Myanmar}]/gu;
const UNSPACED_SCRIPT_RUN_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Thai}\p{Script=Lao}\p{Script=Khmer}\p{Script=Myanmar}]/u;

let cachedWordSegmenter = null;

function getSelectionWordSegmenter() {
  if (typeof Intl === 'undefined' || typeof Intl.Segmenter !== 'function') return null;
  if (!cachedWordSegmenter || cachedWordSegmenter.ctor !== Intl.Segmenter) {
    cachedWordSegmenter = {
      ctor: Intl.Segmenter,
      instance: new Intl.Segmenter('und', { granularity: 'word' }),
    };
  }
  return cachedWordSegmenter.instance;
}

/**
 * Normalize a BCP-47 language tag (e.g. "es-MX", "pt_BR") to its lowercase
 * primary language subtag (e.g. "es", "pt").
 */
export function primaryLangSubtag(tag) {
  const cleaned = String(tag || '').trim().toLowerCase().replace(/_/g, '-');
  return cleaned ? cleaned.split('-')[0] : '';
}

/**
 * Apply a valid BCP-47 primary language subtag as the `lang` attribute on `el`,
 * or remove `lang` when the value is empty, indeterminate (`und`), or invalid.
 * Returns the normalized subtag (or empty string if omitted).
 */
export function setLangAttr(el, rawLang) {
  const subtag = primaryLangSubtag(rawLang);
  const valid = /^[a-z]{2,3}$/.test(subtag) && subtag !== 'und' ? subtag : '';
  if (!el) return valid;
  if (valid) {
    el.setAttribute?.('lang', valid);
  } else {
    el.removeAttribute?.('lang');
  }
  return valid;
}

/**
 * Estimate word count for a user text selection across spaced scripts and
 * unspaced CJK, Hangul, and Southeast Asian scripts.
 */
export function countSelectionWords(text) {
  const trimmed = String(text || '').trim();
  if (!trimmed) return 0;
  const spaced = trimmed.split(/\s+/).filter(Boolean);
  if (spaced.length === 1 && spaced[0].length >= 1000) {
    return Math.floor(spaced[0].length / 5);
  }
  if (UNSPACED_SCRIPT_RUN_RE.test(trimmed)) {
    const seg = getSelectionWordSegmenter();
    if (seg) {
      let count = 0;
      for (const token of spaced) {
        if (UNSPACED_SCRIPT_RUN_RE.test(token)) {
          let tokenWords = 0;
          for (const part of seg.segment(token)) {
            if (part.isWordLike) tokenWords += 1;
          }
          count += Math.max(1, tokenWords);
        } else {
          count += 1;
        }
      }
      return Math.max(spaced.length, count);
    }
  }
  const unspaced = (trimmed.match(UNSPACED_SCRIPT_CHAR_RE) || []).length;
  return Math.max(spaced.length, Math.floor(unspaced / 2));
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

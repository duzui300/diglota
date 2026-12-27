import { fold } from '../../lib/dom.js';
import {
  foldForCompare,
  isTargetStopword,
  minSourceLength,
  minStemLength,
  minWordLength,
  splitTargetTokens,
  stemWord,
  tokensFromOffsets,
} from '../../lib/language.js';

export const STAGE_RANK = { new: 0, learning: 1, young: 2, mature: 3 };

export function normalizeKnownStages(raw) {
  const src = raw || {};
  return {
    lemmas: { ...(src.lemmas || {}) },
    stems: { ...(src.stems || {}) },
    dueLemmas: new Set(src.due_lemmas || []),
    dueStems: new Set(src.due_stems || []),
  };
}

export function wordMastery(word, knownStages, savedSet, pair = null) {
  const p = pair || undefined;
  const folded = foldForCompare(word, p);
  if (!folded) return { stage: null, due: false };
  const minStem = minStemLength(p);
  const minSource = minSourceLength(p);
  const s = folded.length >= minSource ? stemWord(word, p) : '';
  const validStem = s.length >= minStem ? s : '';

  if (knownStages) {
    const exactStage = knownStages.lemmas[folded] || knownStages.lemmas[fold(word)] || null;
    const stemStage = !exactStage && validStem
      ? (knownStages.lemmas[validStem] || knownStages.stems[validStem] || null)
      : null;
    const stage = exactStage || stemStage;
    const due = knownStages.dueLemmas.has(folded)
      || knownStages.dueLemmas.has(fold(word))
      || (Boolean(validStem) && (knownStages.dueLemmas.has(validStem) || knownStages.dueStems.has(validStem)));
    if (stage) return { stage, due };
  }
  if (savedSet && savedSet.has(String(word).toLowerCase())) {
    return { stage: 'new', due: false };
  }
  return { stage: null, due: false };
}

export function isSpanMature(spanText, knownStages, savedSet, pair = null, precomputedTokens = null) {
  const p = pair || undefined;
  const minLen = minWordLength(p);
  const resolved = Array.isArray(precomputedTokens) ? tokensFromOffsets(spanText, precomputedTokens) : null;
  const tokens = resolved || splitTargetTokens(spanText, p);
  const words = tokens
    .filter((seg) => seg.isWord && seg.word)
    .map((seg) => seg.word)
    .filter((w) => foldForCompare(w, p).length >= minLen && !isTargetStopword(w, p));
  if (!words.length) return false;
  return words.every((w) => wordMastery(w, knownStages, savedSet, p).stage === 'mature');
}

export function isFocusTermSaved(term, knownStages, savedSet, pair = null) {
  const raw = String(term || '').trim();
  if (!raw) return false;
  if (savedSet && savedSet.has(raw.toLowerCase())) return true;
  return Boolean(wordMastery(raw, knownStages, savedSet, pair).stage);
}

export function promoteStage(map, key, stage) {
  if (!key) return { changed: false, crossedMature: false };
  const current = map[key];
  if (!current || (STAGE_RANK[stage] ?? 0) > (STAGE_RANK[current] ?? 0)) {
    map[key] = stage;
    const crossedMature = (current === 'mature') !== (stage === 'mature');
    return { changed: true, crossedMature };
  }
  return { changed: false, crossedMature: false };
}

export function focusSaveButtonState(term, saved) {
  const cleanTerm = String(term || '').trim();
  if (saved) {
    return {
      text: 'Saved',
      title: 'Saved in your deck',
      ariaLabel: cleanTerm ? `Saved ${cleanTerm} in your deck` : 'Saved in your deck',
      disabled: true,
    };
  }
  return {
    text: 'Save',
    title: 'Save to your deck',
    ariaLabel: cleanTerm ? `Save ${cleanTerm} to your deck` : 'Save to your deck',
    disabled: false,
  };
}

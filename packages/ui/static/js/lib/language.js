/**
 * Compatibility facade re-exporting language-pair state, morphological
 * stemming, browser voice preferences/scoring, and text tokenization helpers.
 */

export {
  accentChars,
  activeReadingAids,
  baseCode,
  baseDirection,
  baseLangAttr,
  baseName,
  baseTextAttrs,
  ensureLanguagePairDetails,
  findPairById,
  getAllSupportedPairs,
  getAvailablePairs,
  getAvailableProfiles,
  getLanguagePair,
  hasFullLanguagePairMetadata,
  hydrateLanguage,
  isTargetLang,
  isWordSpaced,
  loadLanguagePair,
  minSourceLength,
  minStemLength,
  minWordLength,
  onLanguagePairChange,
  pairLabel,
  proseDirection,
  resetFullProfileCache,
  resolveLanguagePair,
  setLanguagePair,
  setTargetLang,
  setTargetTextAttrs,
  targetCode,
  targetDirAttr,
  targetDirection,
  targetLangAttr,
  targetName,
  targetTextAttrs,
  ttsProfile,
} from './language-state.js';

export {
  isTargetStopword,
  stemWord,
} from './language-stemmer.js';

export {
  buildBrowserVoiceGroups,
  formatBrowserVoiceLabel,
  getActiveVoiceProvider,
  getPreferOnlineBrowserVoices,
  getVoiceOverride,
  getVoiceOverrides,
  isOnlineBrowserVoice,
  listVoicesFor,
  normalizeLocaleTag,
  partitionVoicesFor,
  pickVoiceFor,
  scoreVoice,
  setActiveVoiceProvider,
  setPreferOnlineBrowserVoices,
  setVoiceOverride,
  setVoiceOverrides,
  ttsLangFor,
  ttsRateFor,
} from './speech-voices.js';

export {
  SENTENCE_END,
  blankOut,
  dictionaryForm,
  foldForCompare,
  highlightIn,
  isNonSpacedProfile,
  isNonSpacedRole,
  selectionTarget,
  splitSentencePieces,
  splitTargetTokens,
  tokenizeWords,
  tokensFromOffsets,
} from './language-tokenize.js';

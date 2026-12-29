/**
 * Compatibility facade re-exporting language-pair state, morphological
 * stemming, browser voice preferences/scoring, text tokenization, and
 * study-text helpers.
 */

export {
  accentChars,
  activeReadingAids,
  baseCode,
  baseDirection,
  baseLangAttr,
  baseName,
  baseTextAttrs,
  contextTextAttrs,
  ensureLanguagePairDetails,
  findPairById,
  getAllSupportedPairs,
  getAvailablePairs,
  getAvailableProfiles,
  getLanguagePair,
  hasFullLanguagePairMetadata,
  hydrateLanguage,
  isRegisteredReadingAid,
  isTargetLang,
  isWordSpaced,
  loadLanguagePair,
  minSourceLength,
  minStemLength,
  minWordLength,
  onLanguagePairChange,
  pairLabel,
  proseDirection,
  readingTextAttrs,
  registeredReadingAidIds,
  registeredReadingAids,
  resetFullProfileCache,
  resolveLanguagePair,
  resolveReadingAidMeta,
  setContextTextAttrs,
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
  wrapBdi,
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
  normalizeLangCode,
  normalizeLocaleTag,
  partitionVoicesFor,
  pickVoiceFor,
  resolveVoiceOverride,
  scoreVoice,
  setActiveVoiceProvider,
  setPreferOnlineBrowserVoices,
  setVoiceOverride,
  setVoiceOverrides,
  ttsLangFor,
  ttsRateFor,
} from './speech-voices.js';

export {
  KANJI_CHAR_RE,
  SENTENCE_END,
  TRIM_PUNCT_RE,
  foldForCompare,
  isNonSpacedProfile,
  isNonSpacedRole,
  selectionTarget,
  splitSentencePieces,
  splitTargetTokens,
  tokenizeWords,
  tokensFromOffsets,
} from './language-tokenize.js';

export {
  blankOut,
  dictionaryForm,
  highlightIn,
} from './study-text.js';

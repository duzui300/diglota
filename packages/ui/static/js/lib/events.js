/**
 * Typed cross-module application events.
 */

export const APP_EVENTS = Object.freeze({
  PAIR_CHANGED: 'diglota:pair-changed',
  READER_PAIR_CHANGED: 'diglota:reader-pair-changed',
  WORD_SAVED: 'diglota:word-saved',
  VOCAB_CHANGED: 'diglota:vocab-changed',
  LIBRARY_CHANGED: 'diglota:library-changed',
  READING_MODE_CHANGED: 'diglota:reading-mode-changed',
  SWITCH_TO_PASTE: 'diglota:switch-to-paste',
});

export function emitEvent(type, detail) {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function') return;
  if (typeof CustomEvent === 'undefined') return;
  const init = detail === undefined ? undefined : { detail };
  window.dispatchEvent(new CustomEvent(type, init));
}

export function subscribeEvent(type, handler) {
  if (typeof window === 'undefined' || typeof window.addEventListener !== 'function' || typeof handler !== 'function') {
    return () => {};
  }
  window.addEventListener(type, handler);
  return () => {
    window.removeEventListener?.(type, handler);
  };
}

export function emitPairChanged(pairId) {
  emitEvent(APP_EVENTS.PAIR_CHANGED, { pairId });
}

export function onPairChanged(handler) {
  return subscribeEvent(APP_EVENTS.PAIR_CHANGED, handler);
}

export function emitReaderPairChanged(pair) {
  emitEvent(APP_EVENTS.READER_PAIR_CHANGED, { pair: pair || null, pairId: pair?.id || null });
}

export function onReaderPairChanged(handler) {
  return subscribeEvent(APP_EVENTS.READER_PAIR_CHANGED, handler);
}

export function emitVocabChanged(detail) {
  emitEvent(APP_EVENTS.VOCAB_CHANGED, detail);
}

export function onVocabChanged(handler) {
  return subscribeEvent(APP_EVENTS.VOCAB_CHANGED, handler);
}

export function emitWordSaved(detail) {
  emitEvent(APP_EVENTS.WORD_SAVED, detail);
  const vocabDetail = detail && typeof detail === 'object'
    ? { action: 'save', ...detail }
    : { action: 'save' };
  emitVocabChanged(vocabDetail);
}

export function onWordSaved(handler) {
  return subscribeEvent(APP_EVENTS.WORD_SAVED, handler);
}

export function emitLibraryChanged(detail) {
  emitEvent(APP_EVENTS.LIBRARY_CHANGED, detail);
}

export function onLibraryChanged(handler) {
  return subscribeEvent(APP_EVENTS.LIBRARY_CHANGED, handler);
}

export function emitReadingModeChanged(readingMode) {
  emitEvent(APP_EVENTS.READING_MODE_CHANGED, { readingMode });
}

export function onReadingModeChanged(handler) {
  return subscribeEvent(APP_EVENTS.READING_MODE_CHANGED, handler);
}

export function emitSwitchToPaste(detail) {
  emitEvent(APP_EVENTS.SWITCH_TO_PASTE, detail);
}

export function onSwitchToPaste(handler) {
  return subscribeEvent(APP_EVENTS.SWITCH_TO_PASTE, handler);
}

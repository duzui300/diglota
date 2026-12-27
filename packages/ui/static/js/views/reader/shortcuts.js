import { extractSelectionBilingual } from '../../lib/bilingual-runs.js';
import { extractSelectionPlainText } from '../../lib/dom.js';
import { toast } from '../../lib/toast.js';
import { hasOpenOverlay } from '../../lib/focus.js';
import { baseName, targetName } from '../../lib/language.js';
import { prefs, savePref } from '../../lib/state.js';
import {
  isReaderOpen,
  reader as speechReader,
  speak,
  speakBilingualText,
  stepReadRate,
  stepReading,
  toggleReading,
} from '../../lib/speech.js';

const GLOSS_ORDER = ['adaptive', 'all', 'off'];
const GLOSS_LABELS = {
  adaptive: 'Glosses: adaptive',
  all: 'Glosses: all',
  off: 'Glosses: off',
};

function isTypingTarget(target) {
  return /^(INPUT|TEXTAREA|SELECT)$/.test(target?.tagName || '')
    || Boolean(target && target.isContentEditable);
}

export const READER_SHORTCUTS = Object.freeze({
  r: (_event, ctx) => {
    ctx.toggleReading();
  },
  g: (_event, ctx) => {
    if (ctx.prefs.readingMode === 'target') return;
    const next = GLOSS_ORDER[(GLOSS_ORDER.indexOf(ctx.prefs.glossMode) + 1) % GLOSS_ORDER.length];
    ctx.savePref('glossMode', next);
    ctx.toast(GLOSS_LABELS[next] || 'Glosses: off');
  },
  f: (_event, ctx) => {
    const next = ctx.prefs.readingMode === 'fade' ? 'bilingual' : 'fade';
    ctx.savePref('readingMode', next);
    const baseLabel = ctx.baseName(ctx.pair || undefined);
    ctx.toast(next === 'fade' ? `Fading ${baseLabel}` : `${baseLabel} at full strength`);
  },
  e: (_event, ctx) => {
    const next = ctx.prefs.readingMode === 'target' ? 'bilingual' : 'target';
    ctx.savePref('readingMode', next);
    const langLabel = ctx.targetName(ctx.pair || undefined);
    ctx.toast(next === 'target' ? `${langLabel} only` : 'Diglot mode');
  },
  s: (_event, ctx) => {
    const selection = typeof window !== 'undefined' ? window.getSelection?.() : null;
    const extracted = typeof ctx.extractSelectionBilingual === 'function'
      ? ctx.extractSelectionBilingual(selection, { pair: ctx.pair || undefined })
      : { text: ctx.extractSelectionPlainText(selection), runs: [] };
    const plain = extracted.text || ctx.extractSelectionPlainText(selection);
    if (!plain) return;
    if (extracted.runs?.length && typeof ctx.speakBilingualText === 'function') {
      ctx.speakBilingualText(plain, { runs: extracted.runs, pair: ctx.pair || undefined });
    } else {
      ctx.speak(plain, ctx.pair ? { role: 'auto', pair: ctx.pair } : 'auto');
    }
  },
});

const SENTENCE_STEP_SHORTCUTS = Object.freeze({
  '[': (event, ctx) => {
    event.preventDefault();
    ctx.stepReading(-1);
  },
  ']': (event, ctx) => {
    event.preventDefault();
    ctx.stepReading(1);
  },
});

const SPEED_SHORTCUTS = Object.freeze({
  '-': (event, ctx) => {
    event.preventDefault();
    ctx.toast(`Speed: ${ctx.stepReadRate(-1)}×`);
  },
  _: (event, ctx) => {
    event.preventDefault();
    ctx.toast(`Speed: ${ctx.stepReadRate(-1)}×`);
  },
  '=': (event, ctx) => {
    event.preventDefault();
    ctx.toast(`Speed: ${ctx.stepReadRate(1)}×`);
  },
  '+': (event, ctx) => {
    event.preventDefault();
    ctx.toast(`Speed: ${ctx.stepReadRate(1)}×`);
  },
});

export function createReaderKeydownHandler(deps = {}) {
  const ctx = {
    pair: deps.pair || null,
    prefs: deps.prefs || prefs,
    savePref: deps.savePref || savePref,
    toast: deps.toast || toast,
    hasOpenOverlay: deps.hasOpenOverlay || hasOpenOverlay,
    speechReader: deps.speechReader || speechReader,
    toggleReading: deps.toggleReading || toggleReading,
    stepReading: deps.stepReading || stepReading,
    stepReadRate: deps.stepReadRate || stepReadRate,
    speak: deps.speak || speak,
    speakBilingualText: deps.speakBilingualText || speakBilingualText,
    extractSelectionBilingual: deps.extractSelectionBilingual || extractSelectionBilingual,
    extractSelectionPlainText: deps.extractSelectionPlainText || extractSelectionPlainText,
    baseName: deps.baseName || baseName,
    targetName: deps.targetName || targetName,
  };

  return (event) => {
    if (isTypingTarget(event.target) || ctx.hasOpenOverlay()) return;
    if (!ctx.prefs.shortcutsEnabled || event.ctrlKey || event.metaKey || event.altKey) return;

    const lower = String(event.key || '').toLowerCase();
    const generalHandler = READER_SHORTCUTS[lower];
    if (generalHandler) {
      generalHandler(event, ctx);
      return;
    }

    if (ctx.speechReader.active || ctx.speechReader.paused) {
      const stepHandler = SENTENCE_STEP_SHORTCUTS[event.key];
      if (stepHandler) {
        stepHandler(event, ctx);
        return;
      }
    }

    if (isReaderOpen(ctx.speechReader)) {
      const speedHandler = SPEED_SHORTCUTS[event.key];
      if (speedHandler) speedHandler(event, ctx);
    }
  };
}

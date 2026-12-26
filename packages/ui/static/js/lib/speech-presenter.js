/**
 * Canonical DOM reader presenter, prose run/word extraction, and read-aloud
 * player ARIA label helpers.
 */

import { sentenceRuns as extractSentenceRuns } from './bilingual-runs.js';
import { $, $$, extractPlainText, scrollIntoViewRespectingMotion } from './dom.js';
import { getSpeechPair } from './speech-engine.js';

export const PLAYER_TOGGLE_ARIA_LABELS = Object.freeze({
  play: 'Play read aloud (R)',
  pause: 'Pause read aloud (R)',
  cancelLoading: 'Cancel loading read aloud',
});

export function formatPlaybackSpeedAriaLabel(label) {
  return `Playback speed ${label}`;
}

export function sentenceRuns(sentence, { targetOnly = false, pair = getSpeechPair() } = {}) {
  return extractSentenceRuns(sentence, { targetOnly, pair });
}

export function buildWordRanges(run) {
  if (!run || !Array.isArray(run.nodes) || !run.text) return [];
  const wordEls = [];
  for (const node of run.nodes) {
    if (!node) continue;
    if (node.classList?.contains('w')) {
      wordEls.push(node);
    } else if (typeof node.querySelectorAll === 'function') {
      node.querySelectorAll('.w').forEach((el) => wordEls.push(el));
    }
  }
  if (!wordEls.length) return [];
  const ranges = [];
  let cursor = 0;
  for (const el of wordEls) {
    const label = extractPlainText(el);
    if (!label) continue;
    const idx = run.text.indexOf(label, cursor);
    if (idx >= 0) {
      ranges.push({ el, start: idx, end: idx + label.length });
      cursor = idx + label.length;
    }
  }
  return ranges;
}

export function findWordAtCharIndex(wordRanges, charIndex) {
  if (!wordRanges || !wordRanges.length || typeof charIndex !== 'number') return null;
  for (const item of wordRanges) {
    if (charIndex >= item.start && charIndex < item.end) return item.el;
    if (charIndex < item.start) return item.start - charIndex <= 2 ? item.el : null;
  }
  return null;
}

export function resolveProgressCharIndex(textLength, currentTime, duration, wordTimings) {
  if (Array.isArray(wordTimings) && wordTimings.length) {
    const match = wordTimings.find((w) => currentTime >= w.start && currentTime < w.end);
    if (match && typeof match.charIndex === 'number') return match.charIndex;
  }
  if (!Number.isFinite(duration) || duration <= 0 || !Number.isFinite(currentTime)) return null;
  const ratio = Math.max(0, Math.min(0.9999, currentTime / duration));
  return Math.min(Math.max(0, textLength - 1), Math.floor(ratio * textLength));
}

export const DEFAULT_READER_PRESENTER = Object.freeze({
  getSentences: () => [],
  getSentenceRuns: (sentence, opts) => sentenceRuns(sentence, opts),
  getWordRanges: (run) => buildWordRanges(run),
  scrollSentenceIntoView: () => {},
  highlightSentence: () => {},
  setSentencePaused: () => {},
  highlightRun: () => {},
  highlightWord: () => {},
  clearWordHighlight: () => {},
  clearRunAndWordHighlights: () => {},
});

function getSafeViewportBounds() {
  const canQuery = typeof document !== 'undefined' && typeof document.querySelector === 'function';
  const bar = canQuery ? $('#reader-bar') : null;
  const player = canQuery ? $('#read-player') : null;
  const barRect = bar && !bar.hidden && typeof bar.getBoundingClientRect === 'function'
    ? bar.getBoundingClientRect()
    : null;
  const playerRect = player && !player.hidden && typeof player.getBoundingClientRect === 'function'
    ? player.getBoundingClientRect()
    : null;
  const safeTop = barRect && barRect.bottom > 0 ? barRect.bottom + 8 : 12;
  const safeBottom = playerRect && playerRect.top > 0
    ? Math.min(window.innerHeight, playerRect.top - 8)
    : window.innerHeight - 12;
  return { safeTop, safeBottom };
}

export function createDomReaderPresenter() {
  let activeRunNodes = [];
  let activeWordNode = null;

  const clearRunAndWordHighlights = () => {
    for (const node of activeRunNodes) {
      node?.classList?.remove('speaking-run');
    }
    activeRunNodes = [];
    if (activeWordNode) {
      activeWordNode.classList?.remove('speaking-word');
      activeWordNode = null;
    }
  };

  return {
    getSentences() {
      return typeof document !== 'undefined' && typeof document.querySelectorAll === 'function'
        ? $$('#prose .sent')
        : [];
    },
    getSentenceRuns(sentence, opts) {
      return sentenceRuns(sentence, opts);
    },
    getWordRanges(run) {
      return buildWordRanges(run);
    },
    scrollSentenceIntoView(sentence) {
      if (!sentence || typeof sentence.getBoundingClientRect !== 'function' || typeof window === 'undefined') {
        scrollIntoViewRespectingMotion(sentence, { block: 'nearest', behavior: 'smooth' });
        return;
      }
      const rect = sentence.getBoundingClientRect();
      const { safeTop, safeBottom } = getSafeViewportBounds();
      if (rect.top >= safeTop && rect.bottom <= safeBottom) {
        return;
      }
      scrollIntoViewRespectingMotion(sentence, { block: 'nearest', behavior: 'smooth' });
    },
    highlightSentence(prevNode, nextNode, { paused = false } = {}) {
      if (prevNode && prevNode !== nextNode) {
        prevNode.classList?.remove('speaking', 'speaking-paused');
      }
      if (nextNode) {
        nextNode.classList?.add('speaking');
        nextNode.classList?.toggle('speaking-paused', Boolean(paused));
      }
    },
    setSentencePaused(node, paused) {
      if (!node) return;
      node.classList?.add('speaking');
      node.classList?.toggle('speaking-paused', Boolean(paused));
    },
    highlightRun(run) {
      clearRunAndWordHighlights();
      if (!run || !Array.isArray(run.nodes)) return;
      for (const node of run.nodes) {
        if (node && node.classList) {
          node.classList.add('speaking-run');
          activeRunNodes.push(node);
        }
      }
    },
    highlightWord(hit) {
      if (hit === activeWordNode) return;
      if (activeWordNode) activeWordNode.classList?.remove('speaking-word');
      activeWordNode = hit || null;
      if (activeWordNode) activeWordNode.classList?.add('speaking-word');
    },
    clearWordHighlight() {
      if (activeWordNode) {
        activeWordNode.classList?.remove('speaking-word');
        activeWordNode = null;
      }
    },
    clearRunAndWordHighlights,
  };
}

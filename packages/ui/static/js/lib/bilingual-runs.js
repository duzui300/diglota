/**
 * Unified script- and punctuation-aware bilingual DOM run extraction for
 * selection lookup, saved-word sentence context, and read-aloud playback.
 */

import { STRIP_AID_SELECTOR, extractPlainText, extractSelectionPlainText } from './dom.js';
import { getLanguagePair, isNonSpacedRole, isWordSpaced } from './language.js';

export const PUNCT_ONLY_RE = /^[\p{P}\p{S}\p{M}\s]+$/u;
export const CLOSING_PUNCT_RE = /^[.,!?;:)\]}”’»。、！？）」』】）…؟؛،।॥]+/;
export const OPENING_PUNCT_RE = /[([{“‘«（「『【（¡¿]$/;
const LEADING_COMBINING_MARK_RE = /^\p{M}/u;
const MARKS_ONLY_RE = /^\p{M}+$/u;

const STRIP_AID_PARTS = STRIP_AID_SELECTOR.split(',').map((s) => s.trim()).filter(Boolean);

function collectTextNodes(root, out = []) {
  if (!root) return out;
  if (root.nodeType === 3) {
    out.push(root);
    return out;
  }
  if (typeof document !== 'undefined' && typeof document.createTreeWalker === 'function' && typeof NodeFilter !== 'undefined') {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let current;
    while ((current = walker.nextNode())) out.push(current);
    return out;
  }
  const children = root.childNodes || [];
  for (let i = 0; i < children.length; i += 1) {
    collectTextNodes(children[i], out);
  }
  return out;
}

function elementForNode(node) {
  if (!node) return null;
  if (node.nodeType === 3) return node.parentElement || node.parentNode || null;
  if (node.nodeType === 1 || node.tagName || node.classList) return node;
  return node.parentElement || node.parentNode || null;
}

function elementMatchesStripAidFallback(el) {
  if (!el) return false;
  const tag = el.tagName ? String(el.tagName).toLowerCase() : '';
  return STRIP_AID_PARTS.some((sel) => {
    if (sel.startsWith('.')) return Boolean(el.classList?.contains?.(sel.slice(1)));
    return Boolean(tag && tag === sel.toLowerCase());
  });
}

function isStrippedAidNode(node) {
  const el = elementForNode(node);
  if (!el) return false;
  if (typeof el.matches === 'function' && el.matches(STRIP_AID_SELECTOR)) return true;
  if (typeof el.closest === 'function' && el.closest(STRIP_AID_SELECTOR)) return true;
  return elementMatchesStripAidFallback(el);
}

function bilingualContainerForNode(node) {
  const el = elementForNode(node);
  if (!el || typeof el.closest !== 'function') return null;
  return el.closest('.es, .en');
}

function explicitBilingualRole(node) {
  const span = bilingualContainerForNode(node);
  if (!span) return null;
  return span.classList?.contains?.('es') ? 'target' : 'base';
}

function fallbackBilingualRole(node) {
  const el = elementForNode(node);
  if (!el) return 'base';
  if (typeof el.closest === 'function') {
    return el.closest('.es') ? 'target' : 'base';
  }
  return el.classList?.contains?.('es') ? 'target' : 'base';
}

/**
 * Join two adjacent same-language run fragments using script spacing and
 * opening/closing punctuation rules.
 */
export function joinRunText(existing, addition, role = 'target', pair = null) {
  if (!existing) return addition;
  if (!addition) return existing;
  const effectivePair = pair || getLanguagePair();
  const nonSpaced = !isWordSpaced(role, effectivePair)
    || isNonSpacedRole(role, `${existing}${addition}`, effectivePair);
  if (nonSpaced) return `${existing}${addition}`;
  if (CLOSING_PUNCT_RE.test(addition) || LEADING_COMBINING_MARK_RE.test(addition) || OPENING_PUNCT_RE.test(existing)) {
    return `${existing}${addition}`;
  }
  return `${existing} ${addition}`;
}

function createRunAccumulator({ pair = null, trackNodes = false } = {}) {
  const runs = [];
  let pendingLeadingText = '';
  let pendingLeadingNodes = [];
  let pendingSpace = false;
  let lastContainer = null;

  return {
    breakBoundary() {
      lastContainer = null;
      pendingSpace = true;
    },
    push(role, text, node = null, container = null) {
      const raw = String(text ?? '');
      if (!raw) return;

      const hasLeadingSpace = /^\s/.test(raw);
      const hasTrailingSpace = /\s$/.test(raw);
      const cleaned = raw.replace(/\s+/g, ' ').trim();
      if (!cleaned) {
        pendingSpace = true;
        return;
      }
      if (!role) return;

      if (PUNCT_ONLY_RE.test(cleaned)) {
        const last = runs[runs.length - 1];
        if (last && !OPENING_PUNCT_RE.test(cleaned)) {
          const directConcat = Boolean(
            container
            && lastContainer
            && container === lastContainer
            && last.role === role
            && !pendingSpace
            && !hasLeadingSpace,
          );
          last.text = directConcat
            ? `${last.text}${cleaned}`
            : joinRunText(last.text, cleaned, last.role, pair);
          if (trackNodes && node) last.nodes.push(node);
          lastContainer = last.role === role ? container : null;
          pendingSpace = hasTrailingSpace;
        } else {
          if (!last && MARKS_ONLY_RE.test(cleaned)) return;
          if (hasLeadingSpace || !container || container !== lastContainer) {
            pendingSpace = true;
          }
          pendingLeadingText = pendingLeadingText ? `${pendingLeadingText}${cleaned}` : cleaned;
          if (trackNodes && node) pendingLeadingNodes.push(node);
        }
        return;
      }

      let piece = cleaned;
      const nodes = trackNodes && node ? [node] : [];
      let pieceHasLeadingSpace = hasLeadingSpace;
      if (pendingLeadingText) {
        piece = joinRunText(pendingLeadingText, piece, role, pair);
        if (trackNodes && pendingLeadingNodes.length) {
          nodes.unshift(...pendingLeadingNodes);
        }
        pendingLeadingText = '';
        pendingLeadingNodes = [];
        pieceHasLeadingSpace = false;
      }

      const last = runs[runs.length - 1];
      if (last && last.role === role) {
        const directConcat = Boolean(
          container
          && lastContainer
          && container === lastContainer
          && !pendingSpace
          && !pieceHasLeadingSpace,
        );
        last.text = directConcat
          ? `${last.text}${piece}`
          : joinRunText(last.text, piece, role, pair);
        if (trackNodes && nodes.length) last.nodes.push(...nodes);
      } else if (trackNodes) {
        runs.push({ role, text: piece, nodes });
      } else {
        runs.push({ role, text: piece });
      }
      lastContainer = container;
      pendingSpace = hasTrailingSpace;
    },
    finish() {
      return runs.filter((run) => run.text && !PUNCT_ONLY_RE.test(run.text));
    },
  };
}

function clampedTextOffsets(raw, range, { isStart, isEnd }) {
  const start = isStart ? Math.max(0, Number(range.startOffset) || 0) : 0;
  const end = isEnd
    ? Math.min(raw.length, typeof range.endOffset === 'number' ? range.endOffset : raw.length)
    : raw.length;
  return { start, end };
}

function pushRangeTextSlice(textNode, range, bounds, textParts, acc) {
  if (isStrippedAidNode(textNode)) return;
  const raw = String(textNode.textContent || '');
  const { start, end } = clampedTextOffsets(raw, range, bounds);
  if (end <= start) return;
  const piece = raw.slice(start, end);
  textParts.push(piece);
  acc.push(explicitBilingualRole(textNode), piece, null, bilingualContainerForNode(textNode));
}

function rangeIntersectsNode(range, node) {
  try {
    return Boolean(range.intersectsNode(node));
  } catch {
    return false;
  }
}

function appendMultiNodeRange(range, ancestor, textParts, acc) {
  const textNodes = collectTextNodes(ancestor);
  const hasIntersects = typeof range.intersectsNode === 'function';
  let inBounds = !range.startContainer || range.startContainer.nodeType !== 3;

  for (const textNode of textNodes) {
    if (hasIntersects) {
      if (!rangeIntersectsNode(range, textNode)) continue;
    } else {
      if (textNode === range.startContainer) inBounds = true;
      if (!inBounds) continue;
    }

    pushRangeTextSlice(
      textNode,
      range,
      { isStart: textNode === range.startContainer, isEnd: textNode === range.endContainer },
      textParts,
      acc,
    );

    if (!hasIntersects && textNode === range.endContainer) {
      break;
    }
  }
}

function getLiveRange(selection, index) {
  let range;
  try {
    range = selection.getRangeAt(index);
  } catch {
    return null;
  }
  if (!range || range.collapsed || !range.commonAncestorContainer) return null;
  return range;
}

/**
 * Extract readable plain text and ordered `{ role: 'target' | 'base', text }` runs
 * from a live browser Selection by inspecting explicit `.es`/`.en` DOM ancestry
 * while skipping nodes matching `STRIP_AID_SELECTOR`.
 */
export function extractSelectionBilingual(selection, { pair = null } = {}) {
  if (!selection || selection.isCollapsed) return { text: '', runs: [] };
  if (typeof selection.rangeCount !== 'number' || selection.rangeCount <= 0 || typeof selection.getRangeAt !== 'function') {
    return { text: extractSelectionPlainText(selection), runs: [] };
  }

  const textParts = [];
  const acc = createRunAccumulator({ pair });
  let sawLiveRange = false;

  for (let i = 0; i < selection.rangeCount; i += 1) {
    const range = getLiveRange(selection, i);
    if (!range) continue;
    if (sawLiveRange) acc.breakBoundary();
    sawLiveRange = true;

    const ancestor = range.commonAncestorContainer;
    if (ancestor.nodeType === 3) {
      pushRangeTextSlice(ancestor, range, { isStart: true, isEnd: true }, textParts, acc);
    } else {
      appendMultiNodeRange(range, ancestor, textParts, acc);
    }
  }

  if (!sawLiveRange) {
    return { text: extractSelectionPlainText(selection), runs: [] };
  }

  const text = textParts.join('').replace(/\s+/g, ' ').trim();
  return { text, runs: acc.finish() };
}

/**
 * Extract ordered `{ role: 'target' | 'base', text }` runs from a sentence/paragraph
 * DOM subtree over character range `[start, end)`, skipping `STRIP_AID_SELECTOR`
 * nodes and classifying `.es` descendants as `'target'` with `'base'` fallback.
 */
export function extractContextRuns(clone, start = 0, end = Infinity, { pair = null } = {}) {
  if (!clone) return [];
  const acc = createRunAccumulator({ pair });
  const textNodes = collectTextNodes(clone);
  let pos = 0;

  for (const current of textNodes) {
    const raw = String(current.textContent || '');
    const nextPos = pos + raw.length;
    if (nextPos > start && pos < end && !isStrippedAidNode(current)) {
      const piece = raw.slice(Math.max(0, start - pos), Math.min(raw.length, end - pos));
      acc.push(fallbackBilingualRole(current), piece, null, bilingualContainerForNode(current));
    }
    pos = nextPos;
    if (pos >= end) break;
  }

  return acc.finish();
}

/**
 * Extract ordered `{ role: 'target' | 'base', text, nodes }` runs from a `.sent`
 * container for read-aloud playback, skipping `STRIP_AID_SELECTOR` children and
 * joining adjacent same-role spans with script and punctuation rules.
 */
export function sentenceRuns(sentence, { targetOnly = false, pair = null } = {}) {
  const acc = createRunAccumulator({ pair, trackNodes: true });
  const children = sentence && sentence.children ? Array.from(sentence.children) : [];

  for (const child of children) {
    if (isStrippedAidNode(child)) continue;

    const role = child.classList?.contains?.('es') ? 'target' : 'base';
    if (targetOnly && role !== 'target') continue;

    const text = extractPlainText(child);
    if (!text) continue;

    acc.push(role, text, child);
  }

  return acc.finish();
}

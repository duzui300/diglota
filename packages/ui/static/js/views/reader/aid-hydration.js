/**
 * Reader inline IPA/ruby hydration and adaptive reading-aid peek helpers.
 */

import { $, $$, extractPlainText } from '../../lib/dom.js';
import { localEntry, localIpa } from '../../lib/glossary-cache.js';
import {
  activeReadingAids,
  foldForCompare,
  registeredReadingAidIds,
  resolveReadingAidMeta,
  splitTargetTokens,
} from '../../lib/language.js';
import { compileReadingAidRegex } from '../../lib/language-reading-aids.js';
import { syncAdaptiveRubyTriggers } from '../../components/adaptive-prose.js';
import { createRubyElement, hasExistingRubyChild, splitTrailingOkurigana } from './aid-dom.js';
import { isAdaptiveRubyActive } from './prose-renderer.js';
import { invalidateSectionOffsets } from './scroll-toc.js';

const AID_CLASS_RE = /^aid-([a-z0-9_-]+)$/i;
const NON_AID_ID_CLASSES = new Set(['peek', 'inline', 'inline-full', 'inline-bare']);

function appendIpaCueIfAvailable(el, slug, cacheOpts) {
  if (el.nextElementSibling && el.nextElementSibling.classList.contains('ipa-cue')) return false;
  const word = el.dataset.word;
  if (!word) return false;
  const entry = localEntry(word, slug, cacheOpts);
  const ipa = (entry && entry.ipa) || localIpa(word, slug, cacheOpts);
  if (!ipa) return false;
  const cue = document.createElement('span');
  cue.className = 'ipa-cue';
  cue.setAttribute?.('aria-hidden', 'true');
  cue.textContent = String(ipa);
  el.insertAdjacentElement('afterend', cue);
  return true;
}

function resolveHydrationProse(slug, readerState, options) {
  const prose = options.prose || $('#prose');
  if (!prose) return null;
  if (!options.prose && (!readerState || readerState.article?.slug !== slug)) return null;
  return prose;
}

export function hydrateInlineIpaCuesForState(slug, readerState, options = {}) {
  const pair = options.pair || readerState?.pair || null;
  if (!pair || !activeReadingAids(pair).some((aid) => aid.id === 'ipa')) return;
  const prose = resolveHydrationProse(slug, readerState, options);
  if (!prose) return;
  const cacheOpts = { pair };
  const wordNodes = Array.isArray(options.nodes) ? options.nodes : $$('.w', prose);
  let inserted = 0;
  wordNodes.forEach((el) => {
    if (appendIpaCueIfAvailable(el, slug, cacheOpts)) inserted += 1;
  });
  if (inserted > 0) {
    if (typeof options.onInvalidateOffsets === 'function') {
      options.onInvalidateOffsets();
    } else {
      invalidateSectionOffsets(readerState);
    }
  }
}

export function collectUnannotatedTextNodes(node, out = []) {
  if (!node) return out;
  const tag = String(node.tagName || '').toUpperCase();
  if (tag === 'RUBY' || tag === 'RT' || tag === 'RP') return out;
  if (node.nodeType === 3) {
    if (node.textContent && node.textContent.trim()) out.push(node);
    return out;
  }
  const children = node.childNodes;
  if (children && typeof children[Symbol.iterator] === 'function') {
    for (const child of [...children]) {
      collectUnannotatedTextNodes(child, out);
    }
  }
  return out;
}

export function replaceTextNodeWithNodes(textNode, nodes) {
  if (!textNode || !nodes.length) return;
  if (typeof textNode.replaceWith === 'function') {
    textNode.replaceWith(...nodes);
    return;
  }
  const parent = textNode.parentNode;
  if (!parent || typeof parent.insertBefore !== 'function') return;
  for (const node of nodes) {
    parent.insertBefore(node, textNode);
  }
  parent.removeChild?.(textNode);
}

function isMatchingEntrySurface(entry, word, pair) {
  const entrySurface = entry.display || entry.term || '';
  if (!entrySurface) return true;
  const p = pair || undefined;
  return foldForCompare(entrySurface, p) === foldForCompare(word, p);
}

function resolveAidSpec(aidOrId, pair) {
  if (aidOrId && typeof aidOrId === 'object' && aidOrId.id) {
    return resolveReadingAidMeta(aidOrId, aidOrId.role, aidOrId.lang);
  }
  const aidId = String(aidOrId || '').trim().toLowerCase();
  if (!aidId) return null;
  const active = pair ? activeReadingAids(pair).find((a) => String(a.id).toLowerCase() === aidId) : null;
  return active
    ? resolveReadingAidMeta(active, active.role, active.lang)
    : resolveReadingAidMeta(aidId);
}

export function extractAidText(entry, aid, word) {
  const resolved = (aid && typeof aid === 'object' && aid.aid_script_pattern && aid.card_field)
    ? aid
    : (resolveAidSpec(aid, null) || aid);
  const field = resolved?.card_field || '';
  const raw = field ? entry?.[field] : (entry?.[resolved?.id] ?? entry?.reading);
  const aidText = String(raw || '').trim();
  if (!aidText || aidText === String(word).trim()) return null;
  const aidScriptRe = compileReadingAidRegex(resolved?.aid_script_pattern);
  if (aidScriptRe && !aidScriptRe.test(aidText)) return null;
  return aidText;
}

export function lookupHydrationAid(word, aidOrId, slug, { pair, role } = {}) {
  if (!word) return null;
  const aid = resolveAidSpec(aidOrId, pair);
  if (!aid) return null;
  const scriptRe = compileReadingAidRegex(aid.hydrate_script_pattern);
  if (scriptRe && !scriptRe.test(word)) return null;
  const resolvedRole = role || (aid.role === 'base' ? 'base' : '');
  const cacheOpts = pair || resolvedRole
    ? { ...(pair ? { pair } : {}), ...(resolvedRole ? { role: resolvedRole } : {}) }
    : null;
  const entry = localEntry(word, slug, cacheOpts);
  if (!entry || !isMatchingEntrySurface(entry, word, pair)) return null;
  return extractAidText(entry, aid, word);
}

function buildRubyParts(baseText, aidText, aid, pair = null) {
  const resolved = resolveAidSpec(aid, pair);
  if (resolved?.split_trailing_okurigana) {
    return splitTrailingOkurigana(baseText, aidText);
  }
  return { rubyBase: baseText, rubyAid: aidText, trailingKana: '' };
}

function buildBaseTokenPieces(seg, baseRubyAid, slug, ctx, targetDoc) {
  if (!seg.isWord || !seg.word) {
    return { matched: false, pieces: [seg.text] };
  }
  const aidText = lookupHydrationAid(seg.word, baseRubyAid, slug, ctx);
  if (!aidText) {
    return { matched: false, pieces: [seg.text] };
  }
  const { rubyBase, rubyAid, trailingKana } = buildRubyParts(seg.word, aidText, baseRubyAid);
  const rubyEl = ctx.buildRuby(rubyBase, rubyAid, baseRubyAid.id, targetDoc);
  if (!rubyEl) {
    return { matched: false, pieces: [seg.text] };
  }
  if (rubyEl.dataset) rubyEl.dataset.aidBase = rubyBase;
  else rubyEl.setAttribute?.('data-aid-base', rubyBase);

  const wordIdx = seg.text.indexOf(seg.word);
  const prefix = wordIdx > 0 ? seg.text.slice(0, wordIdx) : '';
  const suffix = wordIdx >= 0 ? seg.text.slice(wordIdx + seg.word.length) : '';
  const pieces = [];
  if (prefix) pieces.push(prefix);
  pieces.push(rubyEl);
  if (trailingKana || suffix) pieces.push(`${trailingKana}${suffix}`);
  return { matched: true, pieces };
}

function coalescePiecesToNodes(pieces, targetDoc) {
  const nodes = [];
  let pendingText = '';
  const flushText = () => {
    if (!pendingText) return;
    if (targetDoc && typeof targetDoc.createTextNode === 'function') {
      nodes.push(targetDoc.createTextNode(pendingText));
    }
    pendingText = '';
  };
  for (const piece of pieces) {
    if (typeof piece === 'string') {
      pendingText += piece;
    } else {
      flushText();
      nodes.push(piece);
    }
  }
  flushText();
  return nodes;
}

export function hydrateBaseTextNode(textNode, baseRubyAid, basePair, slug, ctx) {
  const raw = String(textNode.textContent || '');
  if (!raw.trim()) return 0;
  const tokens = splitTargetTokens(raw, basePair);
  if (!tokens.length) return 0;

  const targetDoc = textNode.ownerDocument || ctx.doc;
  const pieces = [];
  let matched = 0;
  for (const seg of tokens) {
    const result = buildBaseTokenPieces(seg, baseRubyAid, slug, ctx, targetDoc);
    pieces.push(...result.pieces);
    if (result.matched) matched += 1;
  }
  if (matched === 0) return 0;

  const nodes = coalescePiecesToNodes(pieces, targetDoc);
  if (!nodes.length) return 0;
  replaceTextNodeWithNodes(textNode, nodes);
  return matched;
}

function resolveRubyAidsForPair(pair) {
  const rubyAids = activeReadingAids(pair).filter((aid) => aid.kind === 'ruby');
  if (!rubyAids.length) return { targetRubyAids: [], baseRubyAids: [] };
  const targetLang = pair?.target?.code || '';
  const baseLang = pair?.base?.code || '';
  const targetRubyAids = rubyAids.filter(
    (aid) => aid.role === 'target' || (targetLang && aid.lang === targetLang),
  );
  const baseRubyAids = rubyAids.filter(
    (aid) => (aid.role === 'base' || (baseLang && aid.lang === baseLang && aid.lang !== targetLang))
      && (aid.applies_to === 'both' || aid.applies_to === 'base'),
  );
  return { targetRubyAids, baseRubyAids };
}

function collectRubyDescendants(el, out = []) {
  if (!el) return out;
  if (typeof el.querySelectorAll === 'function') {
    const found = [...el.querySelectorAll('ruby')];
    if (found.length) {
      out.push(...found);
      return out;
    }
  }
  const children = el.childNodes || el.children;
  if (children && typeof children[Symbol.iterator] === 'function') {
    for (const child of children) {
      if (String(child?.tagName || '').toUpperCase() === 'RUBY') {
        out.push(child);
      }
      collectRubyDescendants(child, out);
    }
    if (out.length) return out;
  }
  if (typeof el.querySelector === 'function') {
    const first = el.querySelector('ruby');
    if (first) out.push(first);
  }
  return out;
}

function hasExistingRubyAid(el, aidId) {
  const targetId = String(aidId || '').trim().toLowerCase();
  if (!targetId) return hasExistingRubyChild(el);
  if (String(el?.tagName || '').toUpperCase() === 'RUBY' && rubyKindForElement(el) === targetId) {
    return true;
  }
  return collectRubyDescendants(el).some((ruby) => rubyKindForElement(ruby) === targetId);
}

function appendTrailingKana(el, trailingKana, targetDoc) {
  if (!trailingKana) return;
  if (targetDoc && typeof targetDoc.createTextNode === 'function') {
    el.appendChild?.(targetDoc.createTextNode(trailingKana));
  } else {
    el.insertAdjacentText?.('beforeend', trailingKana);
  }
}

function buildWrapperRubyElement(aidText, aidId, targetDoc) {
  if (!targetDoc || typeof targetDoc.createElement !== 'function') return null;
  const ruby = targetDoc.createElement('ruby');
  ruby.className = `aid-${aidId || 'ruby'}`;
  const rpOpen = targetDoc.createElement('rp');
  rpOpen.textContent = '(';
  const rt = targetDoc.createElement('rt');
  rt.className = 'reading-aid';
  rt.textContent = String(aidText ?? '');
  const rpClose = targetDoc.createElement('rp');
  rpClose.textContent = ')';
  return { ruby, rpOpen, rt, rpClose };
}

function wrapWordChildrenInRuby(el, aidText, aidId, targetDoc) {
  const existingChildren = [...(el.childNodes || el.children || [])];
  if (!existingChildren.length) return false;
  const parts = buildWrapperRubyElement(aidText, aidId, targetDoc);
  if (!parts) return false;
  const { ruby, rpOpen, rt, rpClose } = parts;
  for (const child of existingChildren) {
    el.removeChild?.(child);
    ruby.appendChild?.(child);
  }
  if (!el.removeChild && Array.isArray(el.childNodes)) el.childNodes = [];
  if (!el.removeChild && Array.isArray(el.children)) el.children = [];
  ruby.appendChild?.(rpOpen);
  ruby.appendChild?.(rt);
  ruby.appendChild?.(rpClose);
  el.appendChild?.(ruby);
  return true;
}

function hydrateTargetWordNode(el, targetRubyAid, slug, lookupCtx) {
  if (hasExistingRubyAid(el, targetRubyAid.id)) return 0;
  const word = el.dataset?.word;
  const aidText = lookupHydrationAid(word, targetRubyAid, slug, lookupCtx);
  if (!aidText) return 0;
  const targetDoc = el.ownerDocument || lookupCtx.doc;
  if (hasExistingRubyChild(el)) {
    return wrapWordChildrenInRuby(el, aidText, targetRubyAid.id, targetDoc) ? 1 : 0;
  }
  const baseText = String(el.textContent || word);
  const { rubyBase, rubyAid, trailingKana } = buildRubyParts(baseText, aidText, targetRubyAid);
  const rubyEl = lookupCtx.buildRuby(rubyBase, rubyAid, targetRubyAid.id, targetDoc);
  if (!rubyEl) return 0;
  el.textContent = '';
  el.appendChild?.(rubyEl);
  appendTrailingKana(el, trailingKana, targetDoc);
  return 1;
}

function hydrateTargetRubyNodes(prose, targetRubyAids, slug, lookupCtx, options) {
  const wordNodes = Array.isArray(options.nodes) ? options.nodes : $$('.w', prose);
  const orderedAids = [...targetRubyAids].reverse();
  let hydrated = 0;
  wordNodes.forEach((el) => {
    for (const targetRubyAid of orderedAids) {
      hydrated += hydrateTargetWordNode(el, targetRubyAid, slug, lookupCtx);
    }
  });
  return hydrated;
}

function collectTopLevelRubies(node, out = []) {
  if (!node) return out;
  const children = node.childNodes || node.children;
  if (!children || typeof children[Symbol.iterator] !== 'function') return out;
  for (const child of [...children]) {
    const tag = String(child?.tagName || '').toUpperCase();
    if (tag === 'RUBY') {
      out.push(child);
    } else if (tag !== 'RT' && tag !== 'RP') {
      collectTopLevelRubies(child, out);
    }
  }
  return out;
}

function wrapBaseRubyNode(rubyEl, baseRubyAid, slug, baseLookupCtx) {
  if (hasExistingRubyAid(rubyEl, baseRubyAid.id)) return 0;
  const baseWord = String(rubyEl.dataset?.aidBase || extractPlainText(rubyEl) || '').trim();
  if (!baseWord) return 0;
  const aidText = lookupHydrationAid(baseWord, baseRubyAid, slug, baseLookupCtx);
  if (!aidText) return 0;
  const parent = rubyEl.parentNode;
  if (!parent || typeof parent.insertBefore !== 'function') return 0;
  const targetDoc = rubyEl.ownerDocument || baseLookupCtx.doc;
  const parts = buildWrapperRubyElement(aidText, baseRubyAid.id, targetDoc);
  if (!parts) return 0;
  const { ruby, rpOpen, rt, rpClose } = parts;
  if (ruby.dataset) ruby.dataset.aidBase = baseWord;
  else ruby.setAttribute?.('data-aid-base', baseWord);
  parent.insertBefore(ruby, rubyEl);
  parent.removeChild?.(rubyEl);
  ruby.appendChild?.(rubyEl);
  ruby.appendChild?.(rpOpen);
  ruby.appendChild?.(rt);
  ruby.appendChild?.(rpClose);
  return 1;
}

function hydrateBaseRubyNodes(prose, baseRubyAids, pair, slug, lookupCtx, options) {
  const baseNodes = Array.isArray(options.baseNodes) ? options.baseNodes : $$('.en', prose);
  const baseCode = pair?.base?.code || '';
  const targetCode = pair?.target?.code || '';
  const reversePairId = (targetCode && baseCode) ? `${targetCode}-${baseCode}` : pair?.id;
  const basePair = {
    ...pair,
    ...(reversePairId ? { id: reversePairId } : {}),
    base: pair.target,
    target: pair.base,
  };
  const baseLookupCtx = { ...lookupCtx, pair: basePair, role: 'base' };
  const orderedAids = [...baseRubyAids].reverse();
  let hydrated = 0;
  baseNodes.forEach((baseEl) => {
    for (const baseRubyAid of orderedAids) {
      const existingRubies = collectTopLevelRubies(baseEl);
      for (const rubyEl of existingRubies) {
        hydrated += wrapBaseRubyNode(rubyEl, baseRubyAid, slug, baseLookupCtx);
      }
      const textNodes = collectUnannotatedTextNodes(baseEl);
      for (const textNode of textNodes) {
        hydrated += hydrateBaseTextNode(textNode, baseRubyAid, basePair, slug, baseLookupCtx);
      }
    }
  });
  return hydrated;
}

function finalizeRubyHydration(prose, readerState, options) {
  if (typeof options.onSyncAdaptiveRuby === 'function') {
    options.onSyncAdaptiveRuby(prose);
  } else {
    syncAdaptiveRubyTriggers(prose);
  }
  if (typeof options.onInvalidateOffsets === 'function') {
    options.onInvalidateOffsets();
  } else {
    invalidateSectionOffsets(readerState);
  }
}

export function hydrateInlineRubyAidsForState(slug, readerState, options = {}) {
  const pair = options.pair || readerState?.pair || null;
  if (!pair) return 0;
  const { targetRubyAids, baseRubyAids } = resolveRubyAidsForPair(pair);
  if (!targetRubyAids.length && !baseRubyAids.length) return 0;

  const prose = resolveHydrationProse(slug, readerState, options);
  if (!prose) return 0;
  const doc = prose.ownerDocument || (typeof document !== 'undefined' ? document : null);
  const buildRuby = typeof options.createRubyElement === 'function'
    ? options.createRubyElement
    : createRubyElement;
  const lookupCtx = { pair, doc, buildRuby };

  let hydrated = 0;
  if (targetRubyAids.length) {
    hydrated += hydrateTargetRubyNodes(prose, targetRubyAids, slug, lookupCtx, options);
  }
  if (baseRubyAids.length && pair.base) {
    hydrated += hydrateBaseRubyNodes(prose, baseRubyAids, pair, slug, lookupCtx, options);
  }
  if (hydrated > 0) {
    finalizeRubyHydration(prose, readerState, options);
  }
  return hydrated;
}

export function setAidPeek(el, expanded) {
  if (!el) return false;
  const next = Boolean(expanded);
  el.classList?.toggle?.('aid-peek', next);
  if (el.classList?.contains?.('gloss-known')) {
    el.classList.toggle('gloss-peek', next);
  }
  if (el.hasAttribute?.('aria-expanded')) {
    el.setAttribute('aria-expanded', String(next));
  }
  return next;
}

export function toggleAidPeek(el) {
  if (!el) return false;
  const isOpen = Boolean(el.classList?.contains?.('aid-peek') || el.classList?.contains?.('gloss-peek'));
  return setAidPeek(el, !isOpen);
}

export function dismissAllAidPeeks(prose, { except = null } = {}) {
  if (!prose || typeof prose.querySelectorAll !== 'function') return false;
  const active = $$('.aid-peek, .gloss-peek', prose);
  let dismissed = false;
  for (const el of active) {
    if (except && (el === except || el.contains?.(except))) continue;
    setAidPeek(el, false);
    dismissed = true;
  }
  return dismissed;
}

export function rubyKindForElement(el) {
  if (!el) return '';
  if (el.dataset?.aidKind) return el.dataset.aidKind;
  const classList = el.classList;
  if (classList) {
    if (typeof classList[Symbol.iterator] === 'function') {
      for (const cls of classList) {
        const match = String(cls || '').match(AID_CLASS_RE);
        if (match && !NON_AID_ID_CLASSES.has(match[1].toLowerCase())) {
          return match[1].toLowerCase();
        }
      }
    }
    for (const kind of registeredReadingAidIds()) {
      if (classList.contains?.(`aid-${kind}`)) return kind;
    }
  }
  if (typeof el.className === 'string' && el.className) {
    for (const cls of el.className.split(/\s+/)) {
      const match = cls.match(AID_CLASS_RE);
      if (match && !NON_AID_ID_CLASSES.has(match[1].toLowerCase())) {
        return match[1].toLowerCase();
      }
    }
  }
  return '';
}

export function hasHiddenAdaptiveRuby(wordEl) {
  if (!wordEl || !wordEl.classList?.contains?.('stage-mature')) return false;
  if (wordEl.classList?.contains?.('aid-peek')) return false;
  const inlineKind = wordEl.dataset?.aidKind || '';
  if (inlineKind && isAdaptiveRubyActive(inlineKind)) return true;
  return collectRubyDescendants(wordEl).some((ruby) => isAdaptiveRubyActive(rubyKindForElement(ruby)));
}

import {
  $,
  $$,
  STRIP_AID_SELECTOR,
  announce,
  escapeHtml,
  extractPlainText,
  extractSelectionPlainText,
  fold,
  hostOf,
  mdInline,
  safeHttpUrl,
  scrollIntoViewRespectingMotion,
  toast,
} from '../lib/dom.js';
import { api, cacheLocalEntry, ensureGlossary, localEntry } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { emitWordSaved, onReadingModeChanged } from '../lib/events.js';
import {
  applyPrefs,
  prefs,
  refreshDuePill,
  registerRouteCleanup,
  savePref,
  setActiveTab,
} from '../lib/state.js';
import { clearReadingModeClasses } from '../components/shell.js';
import {
  pauseReading,
  readAloud,
  reader as speechReader,
  setSpeechPair,
  speak,
  stepReadRate,
  stepReading,
  stopReading,
  toggleReading,
} from '../lib/speech.js';
import {
  SENTENCE_END,
  activeReadingAids,
  baseName,
  baseTextAttrs,
  foldForCompare,
  getLanguagePair,
  isTargetLang,
  isTargetStopword,
  minStemLength,
  minWordLength,
  pairLabel,
  proseDirection,
  resolveLanguagePair,
  splitSentencePieces,
  splitTargetTokens,
  stemWord,
  syncLanguageLabels,
  targetName,
  targetTextAttrs,
} from '../lib/language.js';
import { hasOpenOverlay } from '../lib/focus.js';
import {
  consumeDismissedPopoverAnchor,
  hideSelectionBar,
  lookupWord,
  wireSelectionBar,
} from '../components/overlays.js';
import { downloadShare } from '../modals/modals.js';
import { invalidateLibraryCache } from './library.js';

let readerState = null;
let activeScrollCleanup = null;
let readerAbortController = null;
let readerFetchGen = 0;

function splitIntoRuns(spans, pair = null) {
  const runs = [];
  for (const span of spans) {
    const pieces = splitSentencePieces(span.text, pair || undefined);
    let cursor = 0;
    pieces.forEach((piece, index) => {
      const idx = span.text.indexOf(piece, cursor);
      const offset = idx >= 0 ? idx : cursor;
      cursor = offset + piece.length;
      runs.push({ span, text: piece, offset, endsSpan: index === pieces.length - 1 });
    });
  }
  return runs;
}

function groupSentences(runs) {
  const sentences = [];
  let current = [];
  for (const run of runs) {
    current.push(run);
    if (SENTENCE_END.test(run.text)) {
      sentences.push(current);
      current = [];
    }
  }
  if (current.length) sentences.push(current);
  return sentences.length ? sentences : [runs];
}

const STAGE_RANK = { new: 0, learning: 1, young: 2, mature: 3 };

function normalizeKnownStages(raw) {
  const src = raw || {};
  return {
    lemmas: { ...(src.lemmas || {}) },
    stems: { ...(src.stems || {}) },
    dueLemmas: new Set(src.due_lemmas || []),
    dueStems: new Set(src.due_stems || []),
  };
}

function wordMastery(word, knownStages, savedSet, pair = null) {
  const p = pair || undefined;
  const folded = foldForCompare(word, p);
  if (!folded) return { stage: null, due: false };
  const minStem = minStemLength(p);
  const s = folded.length >= (minStem + 1) ? stemWord(word, p) : '';
  const validStem = s.length >= minStem ? s : '';

  if (knownStages) {
    const exactStage = knownStages.lemmas[folded] || knownStages.lemmas[fold(word)] || null;
    const stemStage = !exactStage && validStem ? (knownStages.stems[validStem] || null) : null;
    const stage = exactStage || stemStage;
    const due = knownStages.dueLemmas.has(folded)
      || knownStages.dueLemmas.has(fold(word))
      || (Boolean(validStem) && knownStages.dueStems.has(validStem));
    if (stage) return { stage, due };
  }
  if (savedSet && savedSet.has(String(word).toLowerCase())) {
    return { stage: 'new', due: false };
  }
  return { stage: null, due: false };
}

function isSpanMature(spanText, knownStages, savedSet, pair = null, precomputedTokens = null) {
  const p = pair || undefined;
  const minLen = minWordLength(p);
  const tokens = precomputedTokens || splitTargetTokens(spanText, p);
  const words = tokens
    .filter((seg) => seg.isWord && seg.word)
    .map((seg) => seg.word)
    .filter((w) => foldForCompare(w, p).length >= minLen && !isTargetStopword(w, p));
  if (!words.length) return false;
  return words.every((w) => wordMastery(w, knownStages, savedSet, p).stage === 'mature');
}

function targetWordsHtml(text, knownStages, savedSet, pair = null, precomputedTokens = null) {
  const p = pair || undefined;
  const tokens = precomputedTokens || splitTargetTokens(text, p);
  return tokens.map((seg) => {
    if (!seg.isWord) return escapeHtml(seg.text);
    const { stage, due } = wordMastery(seg.word, knownStages, savedSet, p);
    const classes = ['w'];
    if (stage) {
      classes.push('saved', `stage-${stage}`);
    }
    if (due) classes.push('stage-due');
    const stageAttr = stage ? ` data-stage="${escapeHtml(stage)}"` : '';
    return `<span class="${classes.join(' ')}" data-word="${escapeHtml(seg.word)}"${stageAttr} tabindex="0" role="button">${escapeHtml(seg.text)}</span>`;
  }).join('');
}

function aidClassForLang(lang, pair = null) {
  const rubyAid = activeReadingAids(pair || undefined).find((aid) => aid.kind === 'ruby' && aid.lang === lang);
  return rubyAid ? rubyAid.id : 'ruby';
}

function sliceRunAnnotations(span, runOffset, runLength) {
  if (!Array.isArray(span.annotations) || !span.annotations.length) return [];
  const out = [];
  for (const ann of span.annotations) {
    const aid = String(ann?.aid || '').trim();
    if (!aid) continue;
    const relStart = Number(ann.start) - runOffset;
    const relEnd = Number(ann.end) - runOffset;
    if (relEnd <= 0 || relStart >= runLength) continue;
    const start = Math.max(0, relStart);
    const end = Math.min(runLength, relEnd);
    if (end > start) out.push({ start, end, aid });
  }
  out.sort((a, b) => a.start - b.start);
  return out;
}

function renderAnnotatedText(text, annotations, {
  isTarget, lang, knownStages, savedSet, pair = null, precomputedTokens = null,
}) {
  if (!annotations.length) {
    return isTarget ? targetWordsHtml(text, knownStages, savedSet, pair, precomputedTokens) : escapeHtml(text);
  }
  const aidKind = aidClassForLang(lang, pair);
  const parts = [];
  let cursor = 0;
  for (const ann of annotations) {
    if (ann.start < cursor) continue;
    if (ann.start > cursor) {
      const plain = text.slice(cursor, ann.start);
      parts.push(isTarget ? targetWordsHtml(plain, knownStages, savedSet, pair) : escapeHtml(plain));
    }
    const baseText = text.slice(ann.start, ann.end);
    const rubyHtml = `<ruby class="aid-${aidKind}">${escapeHtml(baseText)}<rp>(</rp><rt class="reading-aid">${escapeHtml(ann.aid)}</rt><rp>)</rp></ruby>`;
    if (isTarget) {
      const cleanWord = baseText.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '') || baseText.trim();
      const { stage, due } = wordMastery(cleanWord, knownStages, savedSet, pair);
      const classes = ['w'];
      if (stage) classes.push('saved', `stage-${stage}`);
      if (due) classes.push('stage-due');
      const stageAttr = stage ? ` data-stage="${escapeHtml(stage)}"` : '';
      parts.push(`<span class="${classes.join(' ')}" data-word="${escapeHtml(cleanWord)}"${stageAttr} tabindex="0" role="button">${rubyHtml}</span>`);
    } else {
      parts.push(`<ruby class="aid-${aidKind}" tabindex="0">${escapeHtml(baseText)}<rp>(</rp><rt class="reading-aid">${escapeHtml(ann.aid)}</rt><rp>)</rp></ruby>`);
    }
    cursor = ann.end;
  }
  if (cursor < text.length) {
    const tail = text.slice(cursor);
    parts.push(isTarget ? targetWordsHtml(tail, knownStages, savedSet, pair) : escapeHtml(tail));
  }
  return parts.join('');
}

export function renderSentence(runs, knownStages, savedSet, pair = null) {
  const p = pair || undefined;
  const html = runs.map((run) => {
    const span = run.span;
    const runAnnotations = sliceRunAnnotations(span, run.offset, run.text.length);
    if (!isTargetLang(span.lang, p)) {
      const body = renderAnnotatedText(run.text, runAnnotations, {
        isTarget: false, lang: span.lang, knownStages, savedSet, pair: p,
      });
      return `<bdi class="en" ${baseTextAttrs(p)}>${body}</bdi>`;
    }
    const classes = `es${span.target ? ' target' : ''}${span.bold ? ' bold' : ''}`;
    const canReuseTokens = Boolean(run.offset === 0 && run.endsSpan && !runAnnotations.length && span.gloss);
    const precomputedTokens = canReuseTokens ? splitTargetTokens(run.text, p) : null;
    let gloss = '';
    if (run.endsSpan && span.gloss) {
      const known = isSpanMature(span.text, knownStages, savedSet, p, precomputedTokens);
      const glossClass = known ? 'gloss gloss-known' : 'gloss';
      const wordLabel = String(span.text || '').trim();
      const glossExtra = known
        ? ` tabindex="0" role="button" aria-expanded="false" aria-label="Toggle gloss for ${escapeHtml(wordLabel)}" title="Known word — hover or tap to peek"`
        : '';
      gloss = `<span class="${glossClass}"${glossExtra}><span class="gloss-text">${escapeHtml(span.gloss)}</span></span>`;
    }
    const body = renderAnnotatedText(run.text, runAnnotations, {
      isTarget: true, lang: span.lang, knownStages, savedSet, pair: p, precomputedTokens,
    });
    return `<bdi class="${classes}" ${targetTextAttrs(p)}>${body}</bdi>${gloss}`;
  }).join('');
  return `<span class="sent"><button type="button" class="sent-play" aria-label="Read aloud from this sentence" title="Read aloud from here (or Alt+Click)">▸</button>${html}</span>`;
}

function renderParagraph(block, knownStages, savedSet, pair = null) {
  const sentences = groupSentences(splitIntoRuns(block.spans, pair));
  return sentences.map((runs) => renderSentence(runs, knownStages, savedSet, pair)).join('');
}

function renderBlock(block, index, knownStages, savedSet, pair = null) {
  if (block.kind === 'h') {
    const tag = block.level <= 2 ? 'h2' : 'h3';
    return `<${tag} id="sec-${index}" data-block="${index}" tabindex="-1">${escapeHtml(block.spans.map((s) => s.text).join(''))}</${tag}>`;
  }
  if (block.kind === 'byline') return `<p class="byline-line" data-block="${index}">${escapeHtml(block.spans.map((s) => s.text).join(''))}</p>`;
  if (block.kind === 'date') return `<p class="byline-line" data-block="${index}">${escapeHtml(block.spans.map((s) => s.text).join(''))}</p>`;
  if (block.kind === 'ref') return `<p class="ref" data-block="${index}">${escapeHtml(block.spans.map((s) => s.text).join(''))}</p>`;
  return `<p data-block="${index}">${renderParagraph(block, knownStages, savedSet, pair)}</p>`;
}

function articleSections(article) {
  const seen = new Map();
  const collected = [];
  article.blocks.forEach((block, index) => {
    if (block.kind !== 'h') return;
    const text = block.spans.map((s) => s.text).join('').trim();
    if (!text) return;
    seen.set(text, (seen.get(text) || 0) + 1);
    collected.push({ index, text, level: Math.min(block.level || 2, 4) });
  });
  return collected.filter((section) => seen.get(section.text) === 1);
}

function renderToc(article) {
  const sections = articleSections(article);
  if (sections.length < 2) return '';
  return `<section class="toc-section"><h2>Contents</h2>
    <nav class="toc" id="toc" aria-label="Article contents">
      ${sections.map((section) => `
        <a href="#/read/${encodeURIComponent(article.slug)}"
           data-goto="${escapeHtml(section.index)}" class="toc-link lvl-${section.level}"
           title="${escapeHtml(section.text)}">${escapeHtml(section.text)}</a>`).join('')}
    </nav></section>`;
}

function invalidateSectionOffsets() {
  if (readerState) readerState.sectionsDirty = true;
}

function refreshSectionOffsets(scrollY) {
  if (!readerState || !readerState.sectionEntries || !readerState.sectionsDirty) return;
  for (const entry of readerState.sectionEntries) {
    if (entry.node && entry.node.isConnected !== false) {
      entry.top = entry.node.getBoundingClientRect().top + scrollY;
    } else {
      entry.top = Infinity;
    }
  }
  readerState.sectionsDirty = false;
}

function findCurrentSectionIndex(entries, threshold) {
  let lo = 0;
  let hi = entries.length - 1;
  let match = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (entries[mid].top <= threshold) {
      match = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return match >= 0 ? entries[match].index : -1;
}

function applyCurrentSection(nextIndex) {
  if (!readerState || !readerState.tocLinkByIndex) return;
  if (readerState.currentSectionIndex === nextIndex) return;
  const prevLink = readerState.tocLinkByIndex.get(readerState.currentSectionIndex);
  if (prevLink) {
    prevLink.classList.remove('current');
    prevLink.removeAttribute?.('aria-current');
  }
  const nextLink = readerState.tocLinkByIndex.get(nextIndex);
  if (nextLink) {
    nextLink.classList.add('current');
    nextLink.setAttribute?.('aria-current', 'location');
  }
  readerState.currentSectionIndex = nextIndex;
}

function wireToc(article) {
  const links = $$('#toc .toc-link');
  if (!links.length) return;

  links.forEach((link) => link.addEventListener('click', (event) => {
    event.preventDefault();
    const target = document.getElementById(`sec-${link.dataset.goto}`);
    if (!target) return;
    stopReading({ announceStatus: false });
    scrollIntoViewRespectingMotion(target, { behavior: 'smooth', block: 'start' });
    if (!target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1');
    try {
      target.focus({ preventScroll: true });
    } catch {
      target.focus();
    }
  }));

  const sections = articleSections(article);
  const sectionEntries = sections.map((section) => ({
    index: section.index,
    node: document.getElementById(`sec-${section.index}`),
    top: Infinity,
  }));
  const tocLinkByIndex = new Map(links.map((link) => [Number(link.dataset.goto), link]));

  readerState.sections = sections;
  readerState.tocLinks = links;
  readerState.sectionEntries = sectionEntries;
  readerState.tocLinkByIndex = tocLinkByIndex;
  readerState.sectionsDirty = true;
  readerState.currentSectionIndex = null;

  const onResize = () => invalidateSectionOffsets();
  window.addEventListener('resize', onResize, { passive: true });
  let proseObserver = null;
  const prose = $('#prose');
  if (typeof ResizeObserver !== 'undefined' && prose) {
    proseObserver = new ResizeObserver(onResize);
    proseObserver.observe(prose);
  }
  readerState.tocCleanup = () => {
    window.removeEventListener('resize', onResize);
    if (proseObserver) {
      try { proseObserver.disconnect(); } catch {}
      proseObserver = null;
    }
  };

  markCurrentSection();
}

function markCurrentSection() {
  if (!readerState || !readerState.sectionEntries || !readerState.sectionEntries.length) return;
  const scrollY = window.scrollY || 0;
  refreshSectionOffsets(scrollY);
  const nextIndex = findCurrentSectionIndex(readerState.sectionEntries, scrollY + 120);
  applyCurrentSection(nextIndex);
}

function isFocusTermSaved(term, knownStages, savedSet, pair = null) {
  const raw = String(term || '').trim();
  if (!raw) return false;
  if (savedSet && savedSet.has(raw.toLowerCase())) return true;
  return Boolean(wordMastery(raw, knownStages, savedSet, pair).stage);
}

function renderRail(article, pair = null, knownStages = null, savedSet = null) {
  const p = pair || undefined;
  const stages = knownStages || readerState?.knownStages || null;
  const saved = savedSet || readerState?.saved || null;
  const langDir = targetTextAttrs(p);
  const vocab = article.vocab || [];
  const focus = article.focus || [];
  const grammar = article.grammar || [];
  const toc = renderToc(article);
  if (!vocab.length && !grammar.length && !focus.length && !toc) return '';
  return `<aside class="rail">
    ${toc}
    ${focus.length ? `<section><h2>Focus vocabulary</h2>${focus.map((f) => {
      const alreadySaved = isFocusTermSaved(f.es, stages, saved, p);
      return `
      <div class="vocab-item">
        <div class="vocab-body">
          <div class="vocab-line"><span class="t" ${langDir}>${escapeHtml(f.es)}</span>${f.reading ? ` <span class="reading-aid vocab-reading">(${escapeHtml(f.reading)})</span>` : ''}${f.hanja ? ` <span class="reading-aid vocab-hanja">(${escapeHtml(f.hanja)})</span>` : ''} <span class="g">${escapeHtml(f.en || '')}</span></div>
        </div>
        <button type="button" class="btn ghost xs add" title="Save to your deck" aria-label="Save ${escapeHtml(f.es)} to your deck" data-save-term="${escapeHtml(f.es)}" data-save-gloss="${escapeHtml(f.en || '')}"${f.reading ? ` data-save-reading="${escapeHtml(f.reading)}"` : ''}${f.hanja ? ` data-save-hanja="${escapeHtml(f.hanja)}"` : ''}${alreadySaved ? ' disabled' : ''}>${alreadySaved ? 'Saved' : 'Save'}</button>
      </div>`;
    }).join('')}</section>` : ''}
    ${vocab.length ? `<section><h2>Recycled vocabulary</h2>${vocab.map((v) => `
      <div class="vocab-item">
        <div class="vocab-body">
          <div class="vocab-line"><span class="t" ${langDir}>${escapeHtml(v.term)}</span> <span class="g">${escapeHtml(v.gloss || '')}</span></div>
          ${(v.examples || []).length ? `<div class="g vocab-example" ${langDir}>${mdInline(v.examples[0])}</div>` : ''}
        </div>
      </div>`).join('')}</section>` : ''}
    ${grammar.length ? `<section><h2>Grammar</h2>${grammar.map((g) => `
      <div class="grammar-note"><strong>${mdInline(g.title)}</strong>
        ${g.example ? `<p ${langDir} style="font-family:var(--serif);color:var(--es-ink)">${mdInline(g.example)}</p>` : ''}
        ${g.explanation ? `<p>${mdInline(g.explanation)}</p>` : ''}
      </div>`).join('')}</section>` : ''}
  </aside>`;
}

function textOffsetWithin(root, node) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let offset = 0;
  let current;
  while ((current = walker.nextNode())) {
    if (node.contains(current)) return offset;
    offset += current.textContent.length;
  }
  return -1;
}

function extractContextRuns(clone, start, end) {
  const runs = [];
  const walker = document.createTreeWalker(clone, NodeFilter.SHOW_TEXT);
  let pos = 0;
  let current;
  while ((current = walker.nextNode())) {
    const raw = current.textContent || '';
    const nextPos = pos + raw.length;
    if (nextPos > start && pos < end) {
      const sliceStart = Math.max(0, start - pos);
      const sliceEnd = Math.min(raw.length, end - pos);
      const piece = raw.slice(sliceStart, sliceEnd).replace(/\s+/g, ' ').trim();
      if (piece) {
        const parentEl = current.parentElement;
        const role = parentEl && parentEl.closest('.es') ? 'target' : 'base';
        const last = runs[runs.length - 1];
        if (last && last.role === role) {
          last.text = `${last.text} ${piece}`.replace(/\s+([.,!?;:)\]}”’»。、！？）」』】）])/g, '$1');
        } else {
          runs.push({ role, text: piece });
        }
      }
    }
    pos = nextPos;
    if (pos >= end) break;
  }
  return runs;
}

function sentenceContextAround(node) {
  const paragraph = node.closest('.sent') || node.closest('p, li, blockquote') || node.parentElement;
  if (!paragraph) return { text: node.textContent || '', runs: [] };
  const marker = 'data-diglot-ctx-target';
  node.setAttribute(marker, '1');
  const clone = paragraph.cloneNode(true);
  node.removeAttribute(marker);
  clone.querySelectorAll(STRIP_AID_SELECTOR).forEach((n) => n.remove());
  const clonedNode = clone.hasAttribute(marker) ? clone : clone.querySelector(`[${marker}]`);
  const text = clone.textContent;
  const offset = clonedNode ? textOffsetWithin(clone, clonedNode) : -1;
  if (offset < 0) {
    return {
      text: text.replace(/\s+/g, ' ').trim(),
      runs: extractContextRuns(clone, 0, text.length),
    };
  }
  const nodeLen = clonedNode.textContent.length;
  const before = text.slice(0, offset);
  const after = text.slice(offset + nodeLen);
  const start = Math.max(
    before.lastIndexOf('. '),
    before.lastIndexOf('? '),
    before.lastIndexOf('! '),
    before.lastIndexOf('” '),
    before.lastIndexOf('。'),
    before.lastIndexOf('！'),
    before.lastIndexOf('？'),
  ) + 1;
  const endMatch = after.match(/[.!?。！？]/);
  const end = endMatch ? offset + nodeLen + endMatch.index + 1 : text.length;
  return {
    text: text.slice(start, end).replace(/\s+/g, ' ').trim(),
    runs: extractContextRuns(clone, start, end),
  };
}

function sentenceAround(node) {
  return sentenceContextAround(node).text;
}

function computeScrollPosition(preRead = null) {
  let rect = preRead && preRead.rect ? preRead.rect : null;
  let height = preRead && typeof preRead.height === 'number' ? preRead.height : null;
  const viewportHeight = preRead && typeof preRead.viewportHeight === 'number'
    ? preRead.viewportHeight
    : window.innerHeight;
  if (!rect || height === null) {
    const prose = $('#prose');
    if (!prose) return null;
    rect = prose.getBoundingClientRect();
    height = prose.offsetHeight;
  }
  const seen = Math.min(Math.max(-rect.top + viewportHeight * 0.4, 0), height);
  return Math.min(seen / Math.max(height, 1), 1);
}

function readProgressMetrics() {
  const prose = $('#prose');
  if (!prose) return null;
  const rect = prose.getBoundingClientRect();
  const height = prose.offsetHeight;
  const viewportHeight = window.innerHeight;
  const total = height - viewportHeight * 0.5;
  const seen = Math.min(Math.max(-rect.top + viewportHeight * 0.4, 0), Math.max(total, 1));
  const pct = Math.max(0, Math.min(100, Math.round((seen / Math.max(total, 1)) * 100)));
  const pos = computeScrollPosition({ rect, height, viewportHeight });
  return { pct, pos };
}

function writeProgressMetrics(metrics) {
  if (!metrics) return;
  const { pct, pos } = metrics;
  if (!readerState || readerState.lastProgressPct !== pct) {
    if (readerState) readerState.lastProgressPct = pct;
    const fill = $('#reader-progress-fill');
    if (fill) fill.style.width = `${pct}%`;
    const bar = $('.reader-progress');
    if (bar) bar.setAttribute('aria-valuenow', String(pct));
  }
  if (readerState && pos !== null && readerState.scrollRestored) {
    readerState.lastPosition = pos;
  }
}

function updateProgressBar() {
  writeProgressMetrics(readProgressMetrics());
}

function restoreScroll(position) {
  if (!position || position < 0.02) {
    if (readerState) readerState.scrollRestored = true;
    return;
  }
  requestAnimationFrame(() => {
    const prose = $('#prose');
    if (!prose) return;
    const target = prose.offsetTop + position * prose.offsetHeight - window.innerHeight * 0.3;
    window.scrollTo({ top: Math.max(target, 0), behavior: 'instant' in window ? 'instant' : 'auto' });
    if (readerState) {
      readerState.scrollRestored = true;
      readerState.lastPosition = position;
    }
    updateProgressBar();
    if (position >= 0.08) toast('Resumed where you left off');
  });
}

export function currentReaderProgress(slug) {
  if (!readerState || !readerState.article || readerState.article.slug !== slug) return null;
  const livePos = readerState.scrollRestored ? computeScrollPosition() : null;
  const position = livePos !== null ? livePos : (readerState.lastPosition ?? 0);
  const seconds = Math.max(0, Math.round((Date.now() - readerState.startedAt) / 1000));
  return {
    position,
    seconds,
    completed: Boolean(readerState.article.progress?.completed_at) || position >= 0.98,
  };
}

export async function saveProgress(slug, completed) {
  const prose = $('#prose');
  if (!prose || !readerState) return;
  const position = computeScrollPosition() ?? (readerState.lastPosition ?? 0);
  const seconds = Math.round((Date.now() - readerState.startedAt) / 1000);
  if (seconds < 3 && !completed) return;
  readerState.startedAt = Date.now();
  readerState.lastPosition = position;
  const finished = completed || position >= 0.98;
  try {
    await api(`/api/article/${encodeURIComponent(slug)}/progress`, {
      method: 'POST',
      body: { position, seconds, completed: finished },
    });
    invalidateLibraryCache();
    if (finished) {
      if (readerState && readerState.article?.slug === slug) {
        readerState.article.progress = {
          ...(readerState.article.progress || {}),
          completed_at: readerState.article.progress?.completed_at || new Date().toISOString(),
          position,
        };
        const btn = $('#btn-done');
        if (btn) {
          btn.disabled = true;
          btn.textContent = 'Finished';
          btn.classList.remove('primary');
        }
      }
    }
  } catch (err) {
    logWarn('reader', 'Failed to save reading progress', err, { slug });
  }
}

function pushIndexNode(map, key, node) {
  if (!key) return;
  let list = map.get(key);
  if (!list) {
    list = [];
    map.set(key, list);
  }
  list.push(node);
}

export function buildProseWordIndex(prose, pair = null) {
  const byLower = new Map();
  const byFolded = new Map();
  const byStem = new Map();
  if (!prose) return { prose: null, byLower, byFolded, byStem };
  const p = pair || undefined;
  const minStem = minStemLength(p);
  $$('.w', prose).forEach((el) => {
    const w = el.dataset?.word;
    if (!w) return;
    pushIndexNode(byLower, String(w).toLowerCase(), el);
    const folded = foldForCompare(w, p);
    const simpleFolded = fold(w);
    if (folded) pushIndexNode(byFolded, folded, el);
    if (simpleFolded && simpleFolded !== folded) pushIndexNode(byFolded, simpleFolded, el);
    if (folded && folded.length >= (minStem + 1)) {
      const s = stemWord(w, p);
      if (s.length >= minStem) pushIndexNode(byStem, s, el);
    }
  });
  return { prose, byLower, byFolded, byStem };
}

function promoteStage(map, key, stage) {
  if (!key) return { changed: false, crossedMature: false };
  const current = map[key];
  if (!current || (STAGE_RANK[stage] ?? 0) > (STAGE_RANK[current] ?? 0)) {
    map[key] = stage;
    const crossedMature = (current === 'mature') !== (stage === 'mature');
    return { changed: true, crossedMature };
  }
  return { changed: false, crossedMature: false };
}

function syncSavedFocusButtons(activeState, pair, root = null) {
  const scope = root || (typeof document !== 'undefined' ? document : null);
  if (!scope || typeof scope.querySelectorAll !== 'function') return;
  $$('.rail [data-save-term]', scope).forEach((button) => {
    if (button.disabled) return;
    if (isFocusTermSaved(button.dataset?.saveTerm, activeState.knownStages, activeState.saved, pair)) {
      button.disabled = true;
      button.textContent = 'Saved';
    }
  });
}

function refreshAdaptiveGlosses(activeState = readerState, proseEl = null) {
  const prose = proseEl || $('#prose');
  if (!prose || !activeState) return;
  const pair = activeState.pair || null;
  $$('.gloss', prose).forEach((glossEl) => {
    const prev = glossEl.previousElementSibling;
    if (!prev || !prev.classList.contains('es')) return;
    const plainPrev = extractPlainText(prev);
    const known = isSpanMature(plainPrev, activeState.knownStages, activeState.saved, pair);
    glossEl.classList.toggle('gloss-known', known);
    if (known) {
      const wordLabel = plainPrev.trim();
      glossEl.setAttribute('tabindex', '0');
      glossEl.setAttribute('role', 'button');
      glossEl.setAttribute('aria-expanded', String(glossEl.classList.contains('gloss-peek')));
      glossEl.setAttribute('aria-label', `Toggle gloss for ${wordLabel}`);
      glossEl.title = 'Known word — hover or tap to peek';
    } else {
      glossEl.removeAttribute('tabindex');
      glossEl.removeAttribute('role');
      glossEl.removeAttribute('aria-expanded');
      glossEl.removeAttribute('aria-label');
      glossEl.removeAttribute('title');
      glossEl.classList.remove('gloss-peek');
    }
  });
  invalidateSectionOffsets();
}

export function applySavedWordToProse({
  term,
  lemma,
  word,
  stage = 'new',
  entry = null,
  ipa = null,
  reading = null,
  hanja = null,
  gloss = null,
  pos = null,
  pronunciation_note: pronunciationNote = null,
} = {}, options = {}) {
  const activeState = options.state || readerState;
  if (!activeState) return;
  const pair = activeState.pair || null;
  const slug = activeState.article?.slug || null;
  const activePairId = getLanguagePair().id;
  const isCrossPair = Boolean(pair?.id && pair.id !== activePairId);
  const entryMeta = (entry && typeof entry === 'object')
    ? entry
    : ((ipa || reading || hanja || gloss || pos || pronunciationNote)
      ? {
          term: term || word || lemma,
          lemma: lemma || term || word,
          gloss,
          pos,
          reading,
          hanja,
          ipa,
          pronunciation_note: pronunciationNote,
        }
      : null);
  const forms = [term, lemma, word].filter(Boolean);
  if (entryMeta) {
    const cacheOpts = {
      pair: pair?.id,
      activePair: activePairId,
      skipGlobalGlossary: isCrossPair,
    };
    const surfaceRef = entryMeta.display || entryMeta.term || term || word || lemma;
    const surfaceKey = surfaceRef ? foldForCompare(surfaceRef, pair || undefined) : '';
    const cachedKeys = new Set();
    for (const form of [term, word].filter(Boolean)) {
      const formKey = foldForCompare(form, pair || undefined);
      if (!formKey || cachedKeys.has(formKey)) continue;
      if (!surfaceKey || formKey === surfaceKey) {
        cacheLocalEntry(form, entryMeta, slug, cacheOpts);
        cachedKeys.add(formKey);
      }
    }
    if (lemma) {
      const lemmaKey = foldForCompare(lemma, pair || undefined);
      if (lemmaKey && !cachedKeys.has(lemmaKey)) {
        if (surfaceKey && lemmaKey === surfaceKey) {
          cacheLocalEntry(lemma, entryMeta, slug, cacheOpts);
        } else {
          const existingLemma = localEntry(lemma, slug, cacheOpts);
          const existingMatchesLemma = Boolean(
            existingLemma
            && (!existingLemma.term
              || foldForCompare(existingLemma.term, pair || undefined) === lemmaKey),
          );
          const lemmaMeta = {
            term: lemma,
            lemma,
            gloss: entryMeta.gloss || (existingMatchesLemma ? existingLemma.gloss : '') || '',
            ...(entryMeta.pos || (existingMatchesLemma && existingLemma.pos)
              ? { pos: entryMeta.pos || existingLemma.pos }
              : {}),
            source: entryMeta.source || 'your deck',
            ...(existingMatchesLemma && existingLemma.reading ? { reading: existingLemma.reading } : {}),
            ...(existingMatchesLemma && existingLemma.hanja ? { hanja: existingLemma.hanja } : {}),
            ...(existingMatchesLemma && existingLemma.ipa ? { ipa: existingLemma.ipa } : {}),
            ...(existingMatchesLemma && existingLemma.pronunciation_note
              ? { pronunciation_note: existingLemma.pronunciation_note }
              : {}),
          };
          cacheLocalEntry(lemma, lemmaMeta, slug, cacheOpts);
        }
        cachedKeys.add(lemmaKey);
      }
    }
  }
  const stages = activeState.knownStages;
  const minStem = minStemLength(pair || undefined);
  const affectedLower = new Set();
  const affectedFolded = new Set();
  const affectedStems = new Set();
  let crossedMature = false;

  const trackFormKeys = (rawForm) => {
    const prevEffectiveStage = wordMastery(rawForm, stages, activeState.saved, pair).stage;
    const lower = String(rawForm).toLowerCase();
    if (lower) affectedLower.add(lower);
    const folded = foldForCompare(rawForm, pair || undefined);
    const simpleFolded = fold(rawForm);
    if (folded) {
      affectedFolded.add(folded);
      if (promoteStage(stages.lemmas, folded, stage).crossedMature) crossedMature = true;
    }
    if (simpleFolded && simpleFolded !== folded) {
      affectedFolded.add(simpleFolded);
    }
    if (folded && folded.length >= (minStem + 1)) {
      const s = stemWord(rawForm, pair || undefined);
      if (s.length >= minStem) {
        affectedStems.add(s);
        if (promoteStage(stages.stems, s, stage).crossedMature) crossedMature = true;
      }
    }
    const nextEffectiveStage = wordMastery(rawForm, stages, activeState.saved, pair).stage;
    if ((prevEffectiveStage === 'mature') !== (nextEffectiveStage === 'mature')) {
      crossedMature = true;
    }
  };

  for (const form of forms) {
    const lower = String(form).toLowerCase();
    activeState.saved.add(lower);
    trackFormKeys(form);
    const tokens = splitTargetTokens(String(form), pair || undefined)
      .filter((seg) => seg.isWord && seg.word)
      .map((seg) => seg.word)
      .filter((w) => !isTargetStopword(w, pair || undefined));
    for (const token of tokens) {
      trackFormKeys(token);
    }
  }

  const prose = options.prose || $('#prose');
  if (!prose) return;
  const wordIndex = activeState.wordIndex;
  const useIndex = Boolean(wordIndex && wordIndex.prose === prose && prose.isConnected !== false);
  let targetNodes;
  if (useIndex) {
    const matched = new Set();
    for (const key of affectedLower) {
      const list = wordIndex.byLower.get(key);
      if (list) list.forEach((node) => matched.add(node));
    }
    for (const key of affectedFolded) {
      const list = wordIndex.byFolded.get(key);
      if (list) list.forEach((node) => matched.add(node));
    }
    for (const key of affectedStems) {
      const list = wordIndex.byStem.get(key);
      if (list) list.forEach((node) => matched.add(node));
    }
    targetNodes = [...matched];
  } else {
    targetNodes = $$('.w', prose);
  }

  targetNodes.forEach((el) => {
    const w = el.dataset.word;
    if (!w) return;
    const mastery = wordMastery(w, stages, activeState.saved, pair);
    if (!mastery.stage) return;
    el.classList.add('saved');
    const prevStage = el.dataset.stage;
    if ((prevStage === 'mature') !== (mastery.stage === 'mature')) {
      crossedMature = true;
    }
    if (prevStage && prevStage !== mastery.stage) {
      el.classList.remove(`stage-${prevStage}`);
    }
    el.classList.add(`stage-${mastery.stage}`);
    el.dataset.stage = mastery.stage;
    el.classList.toggle('stage-due', mastery.due);
  });
  syncSavedFocusButtons(activeState, pair, options.railRoot || null);
  if (!options.prose && crossedMature) refreshAdaptiveGlosses(activeState, prose);
  if (slug && (!useIndex || entryMeta?.ipa)) {
    const ipaOpts = options.prose
      ? { pair, prose, ...(useIndex ? { nodes: targetNodes } : {}) }
      : (useIndex ? { nodes: targetNodes } : {});
    hydrateInlineIpaCues(slug, ipaOpts);
  }
}

export async function quickSaveWord(wordEl, slug, options = {}) {
  const word = wordEl.dataset.word;
  if (!word) return;
  const { text: sentence, runs: contextRuns } = sentenceContextAround(wordEl);
  const pair = options.pair || readerState?.pair || null;
  const activePairId = getLanguagePair().id;
  const isCrossPair = Boolean(pair?.id && pair.id !== activePairId);
  let entry = localEntry(word, slug, {
    pair: pair?.id,
    activePair: activePairId,
    skipGlobalGlossary: isCrossPair,
  });
  if (!entry) {
    try {
      const lookupBody = {
        term: word,
        sentence: sentence || '',
        slug: slug || null,
      };
      if (pair?.id) lookupBody.pair = pair.id;
      const looked = await api('/api/word/lookup', {
        method: 'POST',
        body: lookupBody,
      });
      if (looked && !looked.error) entry = looked;
    } catch (err) {
      logWarn('reader', 'Quick-save word lookup failed', err, { slug });
    }
  }
  const termToSave = (entry && (entry.display || entry.term)) || word;
  const lemmaToSave = (entry && (entry.lemma || entry.term)) || word.toLowerCase();
  try {
    await api('/api/word/save', {
      method: 'POST',
      body: {
        term: termToSave,
        lemma: lemmaToSave,
        gloss: (entry && entry.gloss) || null,
        pos: (entry && entry.pos) || null,
        note: entry ? ([entry.sense, entry.note].filter(Boolean).join('. ') || null) : null,
        reading: (entry && entry.reading) || null,
        hanja: (entry && entry.hanja) || null,
        ipa: (entry && entry.ipa) || null,
        pronunciation_note: (entry && entry.pronunciation_note) || null,
        article_slug: slug,
        context: sentence,
        context_runs: contextRuns.length ? contextRuns : null,
      },
    });
    applySavedWordToProse({ term: termToSave, lemma: lemmaToSave, word, stage: 'new', entry });
    emitWordSaved({ term: termToSave, lemma: lemmaToSave, word, stage: 'new', entry });
    toast(`Saved “${lemmaToSave || word}”`, 'ok');
    refreshDuePill();
  } catch (err) {
    toast(err.message, 'err');
  }
}

function findWordInProse(word) {
  const prose = $('#prose');
  if (!prose || !word) return null;
  const pair = readerState?.pair || undefined;
  const targetFolded = foldForCompare(word, pair);
  const minStem = minStemLength(pair);
  const targetStem = targetFolded.length >= (minStem + 1) ? stemWord(word, pair) : '';
  const words = $$('.w', prose);
  const exact = words.find((el) => foldForCompare(el.dataset.word, pair) === targetFolded);
  if (exact) return exact;
  if (targetStem.length >= minStem) {
    return words.find((el) => {
      const f = foldForCompare(el.dataset.word, pair);
      return f.length >= (minStem + 1) && stemWord(el.dataset.word, pair) === targetStem;
    }) || null;
  }
  return null;
}

function pickNextLesson(articles, currentSlug) {
  const others = (articles || []).filter((a) => a.slug !== currentSlug);
  return others.find((a) => {
    const p = a.progress || {};
    return p.position > 0.02 && !p.completed;
  }) || others.find((a) => !(a.progress || {}).completed) || null;
}

function wireReader(article, pair = null) {
  const slug = article.slug;
  const prose = $('#prose');
  if (readerState) {
    readerState.wordIndex = buildProseWordIndex(prose, pair);
  }

  prose.addEventListener('click', (event) => {
    const playBtn = event.target.closest('.sent-play');
    if (playBtn) {
      event.preventDefault();
      event.stopPropagation();
      const sent = playBtn.closest('.sent');
      if (sent) readAloud(sent);
      return;
    }

    const glossEl = event.target.closest('.gloss.gloss-known');
    if (glossEl) {
      event.preventDefault();
      const expanded = glossEl.classList.toggle('gloss-peek');
      glossEl.setAttribute('aria-expanded', String(expanded));
      return;
    }

    if (event.altKey) {
      const sent = event.target.closest('.sent');
      if (sent) {
        event.preventDefault();
        readAloud(sent);
        return;
      }
    }

    const wordEl = event.target.closest('.w');
    if (!wordEl) return;
    const word = wordEl.dataset.word;
    if (!word) return;

    if (event.shiftKey) {
      event.preventDefault();
      quickSaveWord(wordEl, slug);
      return;
    }

    if (window.getSelection()?.toString().trim()) return;
    if (consumeDismissedPopoverAnchor(wordEl)) return;

    if (speechReader.active) pauseReading();
    const { text: sentence, runs: contextRuns } = sentenceContextAround(wordEl);
    lookupWord(word, sentence, slug, wordEl, readerState.saved, { onSaved: applySavedWordToProse, pair, contextRuns });
  });

  prose.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const glossEl = event.target.closest('.gloss.gloss-known');
    if (glossEl) {
      event.preventDefault();
      const expanded = glossEl.classList.toggle('gloss-peek');
      glossEl.setAttribute('aria-expanded', String(expanded));
      return;
    }
    const wordEl = event.target.closest('.w');
    if (!wordEl) return;
    const word = wordEl.dataset.word;
    if (!word) return;
    event.preventDefault();
    if (event.shiftKey && event.key === 'Enter') {
      quickSaveWord(wordEl, slug);
      return;
    }
    if (speechReader.active) pauseReading();
    const { text: sentence, runs: contextRuns } = sentenceContextAround(wordEl);
    lookupWord(word, sentence, slug, wordEl, readerState.saved, { onSaved: applySavedWordToProse, pair, contextRuns });
  });

  $$('.rail [data-save-term]').forEach((button) => button.addEventListener('click', async (event) => {
    event.stopPropagation();
    try {
      const term = button.dataset.saveTerm;
      const result = await api('/api/word/save', {
        method: 'POST',
        body: {
          term,
          gloss: button.dataset.saveGloss || null,
          reading: button.dataset.saveReading || null,
          hanja: button.dataset.saveHanja || null,
          article_slug: slug,
        },
      });
      if (term) {
        applySavedWordToProse({ term, lemma: term, word: term, stage: 'new' });
        emitWordSaved({ term, lemma: term, word: term, stage: 'new' });
      }
      button.textContent = 'Saved';
      button.disabled = true;
      toast(`Saved “${term}”. Your deck now holds ${result.total} words.`);
      refreshDuePill();
    } catch (err) { toast(err.message, 'err'); }
  }));

  $$('[data-look]', $('#view')).forEach((chip) => chip.addEventListener('click', () => {
    const matchEl = findWordInProse(chip.dataset.look);
    const ctx = matchEl ? sentenceContextAround(matchEl) : { text: '', runs: [] };
    lookupWord(chip.dataset.look, ctx.text, slug, chip, readerState.saved, {
      onSaved: applySavedWordToProse,
      pair,
      contextRuns: ctx.runs,
    });
  }));

  wireSelectionBar(slug, pair);
  wireToc(article);

  $('#btn-done').addEventListener('click', async () => {
    const btn = $('#btn-done');
    btn.disabled = true;
    try {
      await api(`/api/article/${encodeURIComponent(slug)}/progress`, {
        method: 'POST',
        body: { completed: true, position: 1 },
      });
      if (readerState) {
        readerState.lastPosition = 1;
        readerState.article.progress = {
          ...(readerState.article.progress || {}),
          completed_at: new Date().toISOString(),
          position: 1,
        };
      }
      invalidateLibraryCache();
      btn.textContent = 'Finished';
      btn.classList.remove('primary');
      toast('Marked as finished', 'ok');
    } catch (err) {
      btn.disabled = false;
      toast(err.message, 'err');
    }
  });

  $('#btn-share').addEventListener('click', () => downloadShare(slug));

  if (activeScrollCleanup) {
    activeScrollCleanup();
    activeScrollCleanup = null;
  }

  let lastSaved = 0;
  let scrollRafId = null;
  let scrollUsingRaf = false;

  const cancelScrollFrame = () => {
    if (scrollRafId === null) return;
    const id = scrollRafId;
    const wasRaf = scrollUsingRaf;
    scrollRafId = null;
    scrollUsingRaf = false;
    if (wasRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(id);
    } else {
      clearTimeout(id);
    }
  };

  const cleanupToc = () => {
    if (readerState && typeof readerState.tocCleanup === 'function') {
      readerState.tocCleanup();
      readerState.tocCleanup = null;
    }
  };

  const flushScrollFrame = () => {
    scrollRafId = null;
    scrollUsingRaf = false;
    // Read phase: gather all layout geometry before mutating the DOM.
    const metrics = readProgressMetrics();
    let nextSectionIndex = null;
    if (readerState && readerState.sectionEntries && readerState.sectionEntries.length) {
      const scrollY = window.scrollY || 0;
      refreshSectionOffsets(scrollY);
      nextSectionIndex = findCurrentSectionIndex(readerState.sectionEntries, scrollY + 120);
    }
    // Write phase: update progress bar and active TOC link only when changed.
    writeProgressMetrics(metrics);
    if (nextSectionIndex !== null) {
      applyCurrentSection(nextSectionIndex);
    }
    const now = Date.now();
    if (now - lastSaved > 6000 && readerState && Math.round((now - readerState.startedAt) / 1000) >= 3) {
      lastSaved = now;
      saveProgress(slug, false);
    }
  };

  const onScroll = () => {
    if (scrollRafId !== null) return;
    if (typeof requestAnimationFrame === 'function') {
      scrollUsingRaf = true;
      scrollRafId = requestAnimationFrame(flushScrollFrame);
    } else {
      scrollUsingRaf = false;
      scrollRafId = setTimeout(flushScrollFrame, 16);
    }
  };

  // Subscribe to diglota:reading-mode-changed via typed events helper.
  const handleReadingModeChanged = (event) => {
    const mode = event?.detail?.readingMode || prefs.readingMode;
    prose.setAttribute('dir', proseDirection(mode, pair || undefined));
  };

  const handleReaderKeydown = (event) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(event.target?.tagName || '')
      || Boolean(event.target && event.target.isContentEditable);
    if (typing || hasOpenOverlay()) return;
    if (!prefs.shortcutsEnabled || event.ctrlKey || event.metaKey || event.altKey) return;

    const langLabel = targetName(pair || undefined);
    const baseLabel = baseName(pair || undefined);
    const key = event.key.toLowerCase();
    if (key === 'r') { toggleReading(); return; }
    if (key === 'g') {
      if (prefs.readingMode === 'target') return;
      const order = ['adaptive', 'all', 'off'];
      const next = order[(order.indexOf(prefs.glossMode) + 1) % order.length];
      savePref('glossMode', next);
      const label = next === 'adaptive' ? 'Glosses: adaptive' : (next === 'all' ? 'Glosses: all' : 'Glosses: off');
      toast(label);
      return;
    }
    if (key === 'f') {
      const next = prefs.readingMode === 'fade' ? 'bilingual' : 'fade';
      savePref('readingMode', next);
      toast(next === 'fade' ? `Fading ${baseLabel}` : `${baseLabel} at full strength`);
      return;
    }
    if (key === 'e') {
      const next = prefs.readingMode === 'target' ? 'bilingual' : 'target';
      savePref('readingMode', next);
      toast(next === 'target' ? `${langLabel} only` : 'Diglot mode');
      return;
    }
    if (key === 's') {
      const selection = window.getSelection();
      const plain = extractSelectionPlainText(selection);
      if (plain) speak(plain, pair ? { role: 'auto', pair } : 'auto');
      return;
    }
    if (speechReader.active || speechReader.paused) {
      if (event.key === '[') {
        event.preventDefault();
        stepReading(-1);
        return;
      }
      if (event.key === ']') {
        event.preventDefault();
        stepReading(1);
        return;
      }
      if (event.key === '-' || event.key === '_') {
        event.preventDefault();
        const next = stepReadRate(-1);
        toast(`Speed: ${next}×`);
        return;
      }
      if (event.key === '=' || event.key === '+') {
        event.preventDefault();
        const next = stepReadRate(1);
        toast(`Speed: ${next}×`);
      }
    }
  };

  const unsubscribeReadingMode = onReadingModeChanged(handleReadingModeChanged);
  document.addEventListener?.('keydown', handleReaderKeydown);
  window.addEventListener('scroll', onScroll, { passive: true });
  const unregister = registerRouteCleanup(() => {
    cancelScrollFrame();
    cleanupToc();
    saveProgress(slug, false);
    unsubscribeReadingMode();
    document.removeEventListener?.('keydown', handleReaderKeydown);
    window.removeEventListener('scroll', onScroll);
    stopReading({ announceStatus: false });
    setSpeechPair(null);
    syncLanguageLabels();
    hideSelectionBar();
    if (readerState) readerState.wordIndex = null;
    activeScrollCleanup = null;
  });
  activeScrollCleanup = () => {
    cancelScrollFrame();
    cleanupToc();
    unsubscribeReadingMode();
    document.removeEventListener?.('keydown', handleReaderKeydown);
    window.removeEventListener('scroll', onScroll);
    if (readerState) readerState.wordIndex = null;
    unregister();
  };
}

export async function viewReader(slug) {
  if (readerAbortController) {
    try { readerAbortController.abort(); } catch {}
    readerAbortController = null;
  }
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  readerAbortController = controller;
  const gen = ++readerFetchGen;

  registerRouteCleanup(() => {
    if (readerAbortController === controller) readerAbortController = null;
    try { controller?.abort(); } catch {}
    readerFetchGen += 1;
  });

  setActiveTab('library');
  const view = $('#view');
  view.className = 'view';
  view.setAttribute('aria-busy', 'true');
  view.innerHTML = '<div class="empty" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Loading article…</span></div>';
  announce('Loading article…');

  const glossaryReady = ensureGlossary(slug).catch((err) => {
    logWarn('reader', 'Failed to preload glossary for reader', err, { slug });
  });

  let article;
  try {
    article = await api(
      `/api/article/${encodeURIComponent(slug)}`,
      controller ? { signal: controller.signal } : {},
    );
  } catch (err) {
    if (err?.name === 'AbortError' || gen !== readerFetchGen) return;
    view.setAttribute('aria-busy', 'false');
    view.innerHTML = `<div class="empty"><h1>Could not open that article</h1><p>${escapeHtml(err.message)}</p></div>`;
    return;
  } finally {
    if (readerAbortController === controller) readerAbortController = null;
    if (gen === readerFetchGen) view.setAttribute('aria-busy', 'false');
  }
  if (gen !== readerFetchGen) return;

  const progress = article.progress || {};
  const globalPair = getLanguagePair();
  const articlePair = resolveLanguagePair(article.language_pair);
  const isCrossPair = Boolean(
    article.language_pair
    && String(articlePair.id || '').toLowerCase() !== String(globalPair.id || '').toLowerCase(),
  );
  const knownStages = normalizeKnownStages(article.known_stages);
  const savedSet = new Set((article.known || []).map((w) => String(w).toLowerCase()));
  readerState = {
    article,
    pair: articlePair,
    startedAt: Date.now(),
    saved: savedSet,
    knownStages,
    lastPosition: Number(progress.position || 0),
    scrollRestored: false,
  };
  setSpeechPair(articlePair);
  $('#reader-bar').hidden = false;
  const fadeBtn = $('#btn-mode-fade');
  if (fadeBtn) {
    fadeBtn.textContent = `Fade ${baseName(articlePair)}`;
    fadeBtn.title = `Fade ${baseName(articlePair)} (F)`;
  }
  const targetOnlyBtn = $('#btn-mode-target');
  if (targetOnlyBtn) {
    targetOnlyBtn.textContent = `${targetName(articlePair)} only`;
    targetOnlyBtn.title = `Read ${targetName(articlePair)} only (E)`;
  }
  clearReadingModeClasses();
  applyPrefs();

  const blocks = article.blocks.map((block, index) => renderBlock(block, index, knownStages, savedSet, articlePair)).join('');
  const rail = renderRail(article, articlePair, knownStages, savedSet);
  const coverage = article.coverage || {};
  const text = coverage.text || {};
  const knownPct = Math.round((text.token_ratio || 0) * 100);
  const langLabel = targetName(articlePair);
  const safeArticleUrl = safeHttpUrl(article.url);
  const ratio = Math.round((article.stats?.target_ratio ?? article.stats?.spanish_ratio ?? 0) * 100);
  const next = article.next_lesson || null;
  const isFinished = Boolean(progress.completed_at);
  const crossPairBadge = isCrossPair
    ? `<span class="chip accent" data-reader-pair="${escapeHtml(articlePair.id)}" title="Reading in ${escapeHtml(pairLabel(articlePair))} while your active pair remains ${escapeHtml(pairLabel(globalPair))}">${escapeHtml(pairLabel(articlePair))}</span>`
    : '';
  const unknownChipAttrs = targetTextAttrs(articlePair);

  view.innerHTML = `
    <div class="reader-wrap ${rail ? 'has-rail' : ''}">
      <div class="article">
        <div class="article-head">
          <h1>${escapeHtml(article.title)}</h1>
          ${article.author ? `<div class="byline">${escapeHtml(article.author)}</div>` : ''}
          <div class="source">
            ${crossPairBadge}
            ${safeArticleUrl ? `<a href="${escapeHtml(safeArticleUrl)}" target="_blank" rel="noopener">${escapeHtml(hostOf(safeArticleUrl))}</a>` : ''}
            <span>${article.stats.words} words</span>
            <span>${ratio}% ${escapeHtml(langLabel)}</span>
          </div>
          ${text.types && knownPct > 0 ? `<div class="coverage-line band-${escapeHtml(coverage.band || '')}">
            <strong>${knownPct}%</strong> of the ${escapeHtml(langLabel)} words here are already in your deck.
            ${escapeHtml(coverage.advice || '')}
            ${(text.unknown || []).length ? `<div class="unknown-words"><span class="muted">New to you</span>
              ${text.unknown.slice(0, 10).map((word) => `<button type="button" class="chip" ${unknownChipAttrs} data-look="${escapeHtml(word)}">${escapeHtml(word)}</button>`).join('')}
            </div>` : ''}
          </div>` : ''}
        </div>
        <div class="prose" id="prose" dir="${proseDirection(prefs.readingMode, articlePair)}">${blocks}</div>

        <div class="article-foot">
          <div class="row article-foot-actions">
            <button type="button" class="btn ${isFinished ? '' : 'primary'}" id="btn-done" ${isFinished ? 'disabled' : ''}>
              ${isFinished ? 'Finished' : 'Mark as finished'}
            </button>
            ${next
              ? `<a class="btn" id="btn-next-lesson" href="#/read/${encodeURIComponent(next.slug)}" title="${escapeHtml(next.title)}">Next lesson →</a>`
              : '<a class="btn" id="btn-next-lesson" href="#/library">Back to library</a>'}
            <span class="spacer"></span>
            <button type="button" class="btn ghost sm" id="btn-share"
                    title="Download this lesson as a Markdown file">Export .md</button>
          </div>
        </div>
      </div>
      ${rail}
    </div>`;

  wireReader(article, articlePair);
  glossaryReady
    .then(() => {
      if (gen !== readerFetchGen) return;
      hydrateInlineIpaCues(slug);
    })
    .catch((err) => {
      logWarn('reader', 'Failed to hydrate reader IPA cues', err, { slug });
    });
  restoreScroll(progress.position);
  updateProgressBar();
}

export function hydrateInlineIpaCues(slug, options = {}) {
  const pair = options.pair || readerState?.pair || null;
  if (!pair || !activeReadingAids(pair).some((aid) => aid.id === 'ipa')) return;
  const prose = options.prose || $('#prose');
  if (!prose || (!options.prose && (!readerState || readerState.article?.slug !== slug))) return;
  const activePairId = getLanguagePair().id;
  const isCrossPair = Boolean(pair?.id && pair.id !== activePairId);
  const wordNodes = Array.isArray(options.nodes) ? options.nodes : $$('.w', prose);
  let inserted = 0;
  wordNodes.forEach((el) => {
    if (el.nextElementSibling && el.nextElementSibling.classList.contains('ipa-cue')) return;
    const word = el.dataset.word;
    if (!word) return;
    const entry = localEntry(word, slug, {
      pair: pair?.id,
      activePair: activePairId,
      skipGlobalGlossary: isCrossPair,
    });
    if (!entry || !entry.ipa) return;
    const cue = document.createElement('span');
    cue.className = 'ipa-cue';
    cue.textContent = String(entry.ipa);
    el.insertAdjacentElement('afterend', cue);
    inserted += 1;
  });
  if (inserted > 0) invalidateSectionOffsets();
}

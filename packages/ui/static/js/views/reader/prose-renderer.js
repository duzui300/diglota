import { extractContextRuns } from '../../lib/bilingual-runs.js';
import { STRIP_AID_SELECTOR, escapeHtml } from '../../lib/dom.js';
import { mdInline, resolveReadingAidKind } from '../../lib/markdown.js';
import {
  SENTENCE_END,
  TRIM_PUNCT_RE,
  activeReadingAids,
  baseTextAttrs,
  isTargetLang,
  readingTextAttrs,
  splitSentencePieces,
  splitTargetTokens,
  targetTextAttrs,
  tokensFromOffsets,
} from '../../lib/language.js';
import { compileReadingAidRegex, resolveReadingAidMeta } from '../../lib/language-reading-aids.js';
import { adaptiveGlossTriggerAttrString, isAdaptiveGlossActive } from '../../components/adaptive-prose.js';
import { buildRubyHtml, createRubyElement } from './aid-dom.js';
import { focusSaveButtonState, isFocusTermSaved, isSpanMature, wordMastery } from './vocab-state.js';

export { buildRubyHtml, createRubyElement };

export function splitIntoRuns(spans, pair = null) {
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

export function groupSentences(runs) {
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

const inlineStripCache = new Map();

function inlineStripRegexForAid(aid) {
  const aidId = String(aid?.id || '').trim().toLowerCase();
  const pattern = typeof aid?.strip_pattern === 'string' ? aid.strip_pattern.trim() : '';
  if (!pattern) return null;
  const cacheKey = `${aidId}:${pattern}`;
  if (inlineStripCache.has(cacheKey)) return inlineStripCache.get(cacheKey);
  const compiled = compileReadingAidRegex(pattern, 'gu');
  inlineStripCache.set(cacheKey, compiled);
  return compiled;
}

export function stripInlineAid(text, patternOrAid) {
  const raw = String(text ?? '');
  if (!raw) return raw;
  const re = typeof patternOrAid === 'string'
    ? compileReadingAidRegex(patternOrAid, 'gu')
    : inlineStripRegexForAid(patternOrAid);
  if (!re) return raw;
  re.lastIndex = 0;
  return raw.replace(re, '');
}

function activeInlineStripAid(pair = null) {
  for (const rawAid of activeReadingAids(pair || undefined)) {
    const aid = resolveReadingAidMeta(rawAid, rawAid.role, rawAid.lang);
    if (aid && aid.kind === 'inline' && aid.role !== 'base' && inlineStripRegexForAid(aid)) {
      return aid;
    }
  }
  return null;
}

function wordSpanHtml(word, innerHtml, knownStages, savedSet, pair = null, { rawText = null, hasRuby = false } = {}) {
  const { stage, due } = wordMastery(word, knownStages, savedSet, pair);
  const classes = ['w'];
  if (stage) classes.push('saved', `stage-${stage}`);
  if (due) classes.push('stage-due');
  const stageAttr = stage ? ` data-stage="${escapeHtml(stage)}"` : '';
  let inlineAttrs = '';
  let contentHtml = innerHtml;
  const inlineAid = !hasRuby ? activeInlineStripAid(pair) : null;
  if (inlineAid) {
    const surface = rawText !== null ? String(rawText) : String(word ?? '');
    const stripped = stripInlineAid(surface, inlineAid);
    if (stripped && stripped !== surface) {
      const aidId = escapeHtml(inlineAid.id);
      classes.push('aid-inline', `aid-${inlineAid.id}`);
      inlineAttrs = ` data-aid-kind="${aidId}" data-vocalized="${escapeHtml(surface)}" data-stripped="${escapeHtml(stripped)}"`;
      contentHtml = `<span class="aid-inline-full">${escapeHtml(surface)}</span><span class="aid-inline-bare" aria-hidden="true">${escapeHtml(stripped)}</span>`;
    }
  }
  return `<span class="${classes.join(' ')}" data-word="${escapeHtml(word)}"${stageAttr}${inlineAttrs} tabindex="0" role="button">${contentHtml}</span>`;
}

export function sliceRunTokens(span, runOffset, runLength, runText = null) {
  if (!Array.isArray(span?.tokens)) return null;
  const text = runText !== null ? String(runText) : String(span.text ?? '').slice(runOffset, runOffset + runLength);
  return tokensFromOffsets(text, span.tokens, runOffset, runLength);
}

export function targetWordsHtml(text, knownStages, savedSet, pair = null, precomputedTokens = null) {
  const p = pair || undefined;
  const resolved = Array.isArray(precomputedTokens) ? tokensFromOffsets(text, precomputedTokens) : null;
  const tokens = resolved || splitTargetTokens(text, p);
  return tokens.map((seg) => {
    if (!seg.isWord) return escapeHtml(seg.text);
    return wordSpanHtml(seg.word, escapeHtml(seg.text), knownStages, savedSet, p, { rawText: seg.text });
  }).join('');
}

function aidClassForLang(lang, pair = null) {
  const rubyAid = activeReadingAids(pair || undefined).find((aid) => aid.kind === 'ruby' && aid.lang === lang);
  return rubyAid ? rubyAid.id : 'ruby';
}

export function sliceRunAnnotations(span, runOffset, runLength) {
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

export function isAdaptiveRubyActive(aidKind) {
  if (typeof document === 'undefined' || !aidKind) return false;
  return Boolean(document.body?.classList?.contains?.(`aid-${aidKind}-adaptive`));
}

function normalizeAnnotations(annotations, textLength) {
  if (!Array.isArray(annotations) || !annotations.length) return [];
  const valid = [];
  for (const ann of annotations) {
    const aid = String(ann?.aid || '').trim();
    const start = Number(ann?.start);
    const end = Number(ann?.end);
    if (!aid || !Number.isFinite(start) || !Number.isFinite(end)) continue;
    const clampedStart = Math.max(0, Math.min(textLength, Math.trunc(start)));
    const clampedEnd = Math.max(0, Math.min(textLength, Math.trunc(end)));
    if (clampedEnd > clampedStart) valid.push({ start: clampedStart, end: clampedEnd, aid });
  }
  valid.sort((a, b) => a.start - b.start || a.end - b.end);
  const nonOverlapping = [];
  let prevEnd = 0;
  for (const ann of valid) {
    if (ann.start < prevEnd) continue;
    nonOverlapping.push(ann);
    prevEnd = ann.end;
  }
  return nonOverlapping;
}

function projectUnitRubyHtml(unitText, unitStart, unitAnns, aidKind) {
  if (!unitAnns.length) return escapeHtml(unitText);
  const parts = [];
  let cursor = 0;
  for (const ann of unitAnns) {
    const relStart = Math.max(cursor, ann.start - unitStart);
    const relEnd = Math.min(unitText.length, ann.end - unitStart);
    if (relEnd <= relStart) continue;
    if (relStart > cursor) parts.push(escapeHtml(unitText.slice(cursor, relStart)));
    const baseText = unitText.slice(relStart, relEnd);
    parts.push(buildRubyHtml(baseText, ann.aid, aidKind));
    cursor = relEnd;
  }
  if (cursor < unitText.length) parts.push(escapeHtml(unitText.slice(cursor)));
  return parts.join('');
}

function renderAnnotatedTargetText(text, validAnns, {
  aidKind, knownStages, savedSet, pair = null, precomputedTokens = null,
}) {
  const p = pair || undefined;
  const resolved = Array.isArray(precomputedTokens) ? tokensFromOffsets(text, precomputedTokens) : null;
  const tokens = resolved || splitTargetTokens(text, p);
  let offset = 0;
  const indexed = tokens.map((seg) => {
    const start = offset;
    const end = start + seg.text.length;
    offset = end;
    return { ...seg, start, end };
  });

  const parts = [];
  let annIdx = 0;

  for (let i = 0; i < indexed.length; i += 1) {
    const uStart = indexed[i].start;
    let uEnd = indexed[i].end;
    let isWord = indexed[i].isWord;
    const tokenWord = indexed[i].word;

    while (annIdx < validAnns.length && validAnns[annIdx].end <= uStart) annIdx += 1;

    let expanded = true;
    while (expanded) {
      expanded = false;
      for (let a = annIdx; a < validAnns.length; a += 1) {
        const ann = validAnns[a];
        if (ann.start >= uEnd) break;
        if (ann.end <= uStart) continue;
        if (ann.end > uEnd) {
          while (i + 1 < indexed.length && indexed[i + 1].start < ann.end) {
            i += 1;
            uEnd = indexed[i].end;
            isWord = isWord || indexed[i].isWord;
          }
          expanded = true;
        }
      }
    }

    const unitAnns = [];
    let a = annIdx;
    while (a < validAnns.length && validAnns[a].start < uEnd) {
      unitAnns.push(validAnns[a]);
      a += 1;
    }
    annIdx = a;

    const unitText = text.slice(uStart, uEnd);
    const innerHtml = projectUnitRubyHtml(unitText, uStart, unitAnns, aidKind);
    const hasAnns = unitAnns.length > 0;
    const cleanWord = hasAnns
      ? (unitText.replace(TRIM_PUNCT_RE, '') || unitText.trim())
      : tokenWord;

    if ((isWord || hasAnns) && cleanWord) {
      parts.push(wordSpanHtml(cleanWord, innerHtml, knownStages, savedSet, p, { rawText: unitText, hasRuby: hasAnns }));
    } else {
      parts.push(innerHtml);
    }
  }
  return parts.join('');
}

export function renderAnnotatedText(text, annotations, {
  isTarget, lang, knownStages, savedSet, pair = null, precomputedTokens = null,
}) {
  const validAnns = normalizeAnnotations(annotations, text.length);
  if (!validAnns.length) {
    return isTarget ? targetWordsHtml(text, knownStages, savedSet, pair, precomputedTokens) : escapeHtml(text);
  }
  const aidKind = aidClassForLang(lang, pair);
  if (isTarget) {
    return renderAnnotatedTargetText(text, validAnns, {
      aidKind, knownStages, savedSet, pair, precomputedTokens,
    });
  }
  const adaptiveBaseRuby = isAdaptiveRubyActive(aidKind);
  const escapedAidKind = escapeHtml(aidKind);
  const parts = [];
  let cursor = 0;
  for (const ann of validAnns) {
    if (ann.start > cursor) parts.push(escapeHtml(text.slice(cursor, ann.start)));
    const baseText = text.slice(ann.start, ann.end);
    const escapedBase = escapeHtml(baseText);
    const triggerAttrs = adaptiveBaseRuby
      ? ` data-aid-base="${escapedBase}" tabindex="0" role="button" aria-expanded="false" aria-label="Toggle ${escapedAidKind} reading for ${escapedBase}"`
      : ` data-aid-base="${escapedBase}"`;
    parts.push(buildRubyHtml(baseText, ann.aid, aidKind, triggerAttrs));
    cursor = ann.end;
  }
  if (cursor < text.length) parts.push(escapeHtml(text.slice(cursor)));
  return parts.join('');
}

function renderSpanGloss(span, knownStages, savedSet, pair, precomputedTokens) {
  const known = isSpanMature(span.text, knownStages, savedSet, pair, precomputedTokens);
  const glossClass = known ? 'gloss gloss-known' : 'gloss';
  const wordLabel = String(span.text || '').trim();
  const adaptive = known && isAdaptiveGlossActive();
  const dataAttr = known ? ` data-gloss-word="${escapeHtml(wordLabel)}"` : '';
  const glossExtra = adaptive ? adaptiveGlossTriggerAttrString(wordLabel, false) : '';
  return `<bdi class="${glossClass}" ${baseTextAttrs(pair)}${dataAttr}${glossExtra}><span class="gloss-text">${escapeHtml(span.gloss)}</span></bdi>`;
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
    const serverRunTokens = sliceRunTokens(span, run.offset, run.text.length, run.text);
    const canReuseTokens = Boolean(run.offset === 0 && run.endsSpan && span.gloss);
    const precomputedTokens = serverRunTokens || (canReuseTokens ? splitTargetTokens(run.text, p) : null);
    const glossTokens = (run.endsSpan && span.gloss)
      ? (run.offset === 0 ? precomputedTokens : sliceRunTokens(span, 0, span.text.length, span.text))
      : null;
    const gloss = (run.endsSpan && span.gloss)
      ? renderSpanGloss(span, knownStages, savedSet, p, glossTokens)
      : '';
    const body = renderAnnotatedText(run.text, runAnnotations, {
      isTarget: true, lang: span.lang, knownStages, savedSet, pair: p, precomputedTokens,
    });
    return `<bdi class="${classes}" ${targetTextAttrs(p)}>${body}</bdi>${gloss}`;
  }).join('');
  return `<span class="sent"><button type="button" class="sent-play" aria-label="Read aloud from this sentence" title="Read aloud from here (or Alt+Click)">▸</button>${html}</span>`;
}

export function renderParagraph(block, knownStages, savedSet, pair = null) {
  const sentences = groupSentences(splitIntoRuns(block.spans, pair));
  return sentences.map((runs) => renderSentence(runs, knownStages, savedSet, pair)).join('');
}

function renderInlineSpans(spans, knownStages, savedSet, pair = null) {
  const p = pair || undefined;
  return (spans || []).map((span) => {
    if (!isTargetLang(span.lang, p)) {
      const body = renderAnnotatedText(span.text, span.annotations, {
        isTarget: false, lang: span.lang, knownStages, savedSet, pair: p,
      });
      return `<bdi class="en" ${baseTextAttrs(p)}>${body}</bdi>`;
    }
    const classes = `es${span.target ? ' target' : ''}${span.bold ? ' bold' : ''}`;
    const serverTokens = sliceRunTokens(span, 0, span.text.length, span.text);
    const precomputedTokens = serverTokens || (span.gloss ? splitTargetTokens(span.text, p) : null);
    const gloss = span.gloss
      ? renderSpanGloss(span, knownStages, savedSet, p, precomputedTokens)
      : '';
    const body = renderAnnotatedText(span.text, span.annotations, {
      isTarget: true, lang: span.lang, knownStages, savedSet, pair: p, precomputedTokens,
    });
    return `<bdi class="${classes}" ${targetTextAttrs(p)}>${body}</bdi>${gloss}`;
  }).join('');
}

export function renderBlock(block, index, knownStages, savedSet, pair = null) {
  if (block.kind === 'h') {
    const tag = block.level <= 2 ? 'h2' : 'h3';
    return `<${tag} id="sec-${index}" data-block="${index}" tabindex="-1">${renderInlineSpans(block.spans, knownStages, savedSet, pair)}</${tag}>`;
  }
  if (block.kind === 'byline' || block.kind === 'date') {
    return `<p class="byline-line" data-block="${index}">${renderInlineSpans(block.spans, knownStages, savedSet, pair)}</p>`;
  }
  if (block.kind === 'ref') {
    return `<p class="ref" data-block="${index}">${renderInlineSpans(block.spans, knownStages, savedSet, pair)}</p>`;
  }
  return `<p data-block="${index}">${renderParagraph(block, knownStages, savedSet, pair)}</p>`;
}

export function articleSections(article) {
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

export function renderToc(article) {
  const sections = articleSections(article);
  if (sections.length < 2) return '';
  return `<section class="toc-section"><h2>Contents</h2>
    <nav class="toc" id="toc" aria-label="Article contents">
      ${sections.map((section) => `
        <a href="#/read/${encodeURIComponent(article.slug)}"
           data-goto="${escapeHtml(section.index)}" class="toc-link lvl-${section.level}"
           dir="auto" title="${escapeHtml(section.text)}">${escapeHtml(section.text)}</a>`).join('')}
    </nav></section>`;
}

export function defaultFocusItemHtml(f, langDir, alreadySaved, pair = null) {
  const btn = focusSaveButtonState(f.es, alreadySaved);
  const readingKind = f.reading ? resolveReadingAidKind(f.reading, pair) : '';
  const readingAttrs = f.reading ? readingTextAttrs(f.reading, pair) : '';
  const baseAttrs = baseTextAttrs(pair);
  return `
      <div class="vocab-item">
        <div class="vocab-body">
          <div class="vocab-line"><span class="t" ${langDir}>${escapeHtml(f.es)}</span>${f.reading ? ` <span class="reading-aid vocab-reading aid-${escapeHtml(readingKind)}" ${readingAttrs}>(${escapeHtml(f.reading)})</span>` : ''}${f.hanja ? ` <span class="reading-aid vocab-hanja aid-hanja" lang="zh-Hant">(${escapeHtml(f.hanja)})</span>` : ''}${f.ipa ? ` <span class="ipa-cue vocab-ipa aid-ipa">${escapeHtml(f.ipa)}</span>` : ''} <span class="g" ${baseAttrs}>${escapeHtml(f.en || '')}</span></div>
        </div>
        <button type="button" class="btn ghost xs add" title="${escapeHtml(btn.title)}" aria-label="${escapeHtml(btn.ariaLabel)}" data-save-term="${escapeHtml(f.es)}" data-save-gloss="${escapeHtml(f.en || '')}"${f.reading ? ` data-save-reading="${escapeHtml(f.reading)}"` : ''}${f.hanja ? ` data-save-hanja="${escapeHtml(f.hanja)}"` : ''}${btn.disabled ? ' aria-disabled="true"' : ''}>${escapeHtml(btn.text)}</button>
      </div>`;
}

export function renderRail(article, pair = null, knownStages = null, savedSet = null, options = {}) {
  const p = pair || undefined;
  const langDir = targetTextAttrs(p);
  const baseAttrs = baseTextAttrs(p);
  const vocab = article.vocab || [];
  const focus = article.focus || [];
  const grammar = article.grammar || [];
  const toc = renderToc(article);
  if (!vocab.length && !grammar.length && !focus.length && !toc) return '';
  const focusRenderer = typeof options.renderFocusItem === 'function'
    ? options.renderFocusItem
    : defaultFocusItemHtml;
  return `<aside class="rail">
    ${toc}
    ${focus.length ? `<section><h2>Focus vocabulary</h2>${focus.map((f) => focusRenderer(f, langDir, isFocusTermSaved(f.es, knownStages, savedSet, p), p)).join('')}</section>` : ''}
    ${vocab.length ? `<section><h2>Recycled vocabulary</h2>${vocab.map((v) => {
      const readingKind = v.reading ? resolveReadingAidKind(v.reading, p) : '';
      const readingAttrs = v.reading ? readingTextAttrs(v.reading, p) : '';
      return `
      <div class="vocab-item">
        <div class="vocab-body">
          <div class="vocab-line"><span class="t" ${langDir}>${escapeHtml(v.term)}</span>${v.reading ? ` <span class="reading-aid vocab-reading aid-${escapeHtml(readingKind)}" ${readingAttrs}>(${escapeHtml(v.reading)})</span>` : ''}${v.hanja ? ` <span class="reading-aid vocab-hanja aid-hanja" lang="zh-Hant">(${escapeHtml(v.hanja)})</span>` : ''}${v.ipa ? ` <span class="ipa-cue vocab-ipa aid-ipa">${escapeHtml(v.ipa)}</span>` : ''} <span class="g" ${baseAttrs}>${escapeHtml(v.gloss || '')}</span></div>
          ${(v.examples || []).length ? `<div class="g vocab-example" ${langDir}>${mdInline(v.examples[0], p)}</div>` : ''}
        </div>
      </div>`;
    }).join('')}</section>` : ''}
    ${grammar.length ? `<section><h2>Grammar</h2>${grammar.map((g) => `
      <div class="grammar-note"><strong ${baseAttrs}>${mdInline(g.title, p)}</strong>
        ${g.example ? `<p ${langDir} style="font-family:var(--serif);color:var(--es-ink)">${mdInline(g.example, p)}</p>` : ''}
        ${g.explanation ? `<p ${baseAttrs}>${mdInline(g.explanation, p)}</p>` : ''}
      </div>`).join('')}</section>` : ''}
  </aside>`;
}

export function textOffsetWithin(root, node) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let offset = 0;
  let current;
  while ((current = walker.nextNode())) {
    if (node.contains(current)) return offset;
    offset += current.textContent.length;
  }
  return -1;
}

export { extractContextRuns };

export function sentenceContextAround(node) {
  const paragraph = node.closest('.sent') || node.closest('p, h2, h3, li, blockquote') || node.parentElement;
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
    before.lastIndexOf('؟'),
    before.lastIndexOf('؛'),
  ) + 1;
  const endMatch = after.match(/[.!?。！？؟؛]/);
  const end = endMatch ? offset + nodeLen + endMatch.index + 1 : text.length;
  return {
    text: text.slice(start, end).replace(/\s+/g, ' ').trim(),
    runs: extractContextRuns(clone, start, end),
  };
}

export function sentenceAround(node) {
  return sentenceContextAround(node).text;
}

import { $, $$, extractPlainText, fold } from '../../lib/dom.js';
import { toast } from '../../lib/toast.js';
import { isAriaDisabled, setAriaDisabled } from '../../lib/busy-action.js';
import { api } from '../../lib/api.js';
import { cacheLocalEntry, localEntry } from '../../lib/glossary-cache.js';
import { logWarn } from '../../lib/diag.js';
import { emitWordSaved } from '../../lib/events.js';
import { refreshDuePill } from '../../lib/state.js';
import {
  foldForCompare,
  isTargetStopword,
  minSourceLength,
  minStemLength,
  splitTargetTokens,
  stemWord,
} from '../../lib/language.js';
import {
  applyAdaptiveGlossTrigger,
  isAdaptiveGlossActive,
} from '../../components/adaptive-prose.js';
import { splitTrailingOkurigana } from './aid-dom.js';
import {
  hydrateInlineIpaCuesForState,
  hydrateInlineRubyAidsForState,
} from './aid-hydration.js';
import { sentenceContextAround } from './prose-renderer.js';
import { invalidateSectionOffsets } from './scroll-toc.js';
import {
  STAGE_RANK,
  focusSaveButtonState,
  isFocusTermSaved,
  isSpanMature,
  normalizeKnownStages,
  promoteStage,
  wordMastery,
} from './vocab-state.js';

export {
  STAGE_RANK,
  focusSaveButtonState,
  hydrateInlineIpaCuesForState,
  hydrateInlineRubyAidsForState,
  isFocusTermSaved,
  isSpanMature,
  normalizeKnownStages,
  promoteStage,
  splitTrailingOkurigana,
  wordMastery,
};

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
  const minSource = minSourceLength(p);
  $$('.w', prose).forEach((el) => {
    const w = el.dataset?.word;
    if (!w) return;
    pushIndexNode(byLower, String(w).toLowerCase(), el);
    const folded = foldForCompare(w, p);
    const simpleFolded = fold(w);
    if (folded) pushIndexNode(byFolded, folded, el);
    if (simpleFolded && simpleFolded !== folded) pushIndexNode(byFolded, simpleFolded, el);
    if (folded && folded.length >= minSource) {
      const s = stemWord(w, p);
      if (s.length >= minStem) pushIndexNode(byStem, s, el);
    }
  });
  return { prose, byLower, byFolded, byStem };
}

export function applyFocusSaveButtonState(button, term, saved) {
  if (!button) return;
  const state = focusSaveButtonState(term, saved);
  setAriaDisabled(button, state.disabled);
  button.textContent = state.text;
  button.title = state.title;
  button.setAttribute?.('aria-label', state.ariaLabel);
}

export function syncSavedFocusButtons(activeState, pair, root = null) {
  const scope = root || (typeof document !== 'undefined' ? document : null);
  if (!scope || typeof scope.querySelectorAll !== 'function') return;
  $$('.rail [data-save-term]', scope).forEach((button) => {
    const term = button.dataset?.saveTerm || '';
    if (isAriaDisabled(button)) {
      applyFocusSaveButtonState(button, term, true);
      return;
    }
    if (isFocusTermSaved(term, activeState.knownStages, activeState.saved, pair)) {
      applyFocusSaveButtonState(button, term, true);
    }
  });
}

export function refreshAdaptiveGlosses(activeState, proseEl = null, onInvalidateOffsets = null) {
  const prose = proseEl || $('#prose');
  if (!prose || !activeState) return;
  const pair = activeState.pair || null;
  const adaptive = isAdaptiveGlossActive();
  $$('.gloss', prose).forEach((glossEl) => {
    const prev = glossEl.previousElementSibling;
    if (!prev || !prev.classList.contains('es')) return;
    const plainPrev = extractPlainText(prev);
    const renderedWords = typeof prev.querySelectorAll === 'function'
      ? $$('.w', prev)
        .map((el) => el.dataset?.word)
        .filter(Boolean)
        .map((word) => ({ text: word, isWord: true, word }))
      : [];
    const known = isSpanMature(
      plainPrev,
      activeState.knownStages,
      activeState.saved,
      pair,
      renderedWords.length ? renderedWords : null,
    );
    glossEl.classList.toggle('gloss-known', known);
    const wordLabel = plainPrev.trim();
    if (known) {
      if (glossEl.dataset) glossEl.dataset.glossWord = wordLabel;
    } else if (glossEl.dataset) {
      delete glossEl.dataset.glossWord;
    }
    applyAdaptiveGlossTrigger(glossEl, known && adaptive, wordLabel);
  });
  if (typeof onInvalidateOffsets === 'function') {
    onInvalidateOffsets();
  } else {
    invalidateSectionOffsets(activeState);
  }
}

function buildEntryMeta(payload) {
  const { term, lemma, word, entry, ipa, reading, hanja, gloss, pos, pronunciation_note: pronunciationNote } = payload;
  if (entry && typeof entry === 'object') return entry;
  if (!(ipa || reading || hanja || gloss || pos || pronunciationNote)) return null;
  return {
    term: term || word || lemma,
    lemma: lemma || term || word,
    gloss,
    pos,
    reading,
    hanja,
    ipa,
    pronunciation_note: pronunciationNote,
  };
}

function cacheSavedEntryForms({ term, lemma, word, entryMeta, slug, pair }) {
  if (!entryMeta) return;
  const cacheOpts = pair ? { pair } : null;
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
  if (!lemma) return;
  const lemmaKey = foldForCompare(lemma, pair || undefined);
  if (!lemmaKey || cachedKeys.has(lemmaKey)) return;
  cacheLocalEntry(lemma, entryMeta, slug, cacheOpts);
}

function collectAffectedKeys(forms, activeState, stage, pair) {
  const stages = activeState.knownStages;
  const p = pair || undefined;
  const minStem = minStemLength(p);
  const minSource = minSourceLength(p);
  const affectedLower = new Set();
  const affectedFolded = new Set();
  const affectedStems = new Set();
  let crossedMature = false;

  const trackFormKeys = (rawForm) => {
    const prevStage = wordMastery(rawForm, stages, activeState.saved, pair).stage;
    const lower = String(rawForm).toLowerCase();
    if (lower) affectedLower.add(lower);
    const folded = foldForCompare(rawForm, p);
    const simpleFolded = fold(rawForm);
    if (folded) {
      affectedFolded.add(folded);
      if (promoteStage(stages.lemmas, folded, stage).crossedMature) crossedMature = true;
    }
    if (simpleFolded && simpleFolded !== folded) affectedFolded.add(simpleFolded);
    if (folded && folded.length >= minSource) {
      const s = stemWord(rawForm, p);
      if (s.length >= minStem) {
        affectedStems.add(s);
        if (promoteStage(stages.stems, s, stage).crossedMature) crossedMature = true;
      }
    }
    const nextStage = wordMastery(rawForm, stages, activeState.saved, pair).stage;
    if ((prevStage === 'mature') !== (nextStage === 'mature')) crossedMature = true;
  };

  for (const form of forms) {
    activeState.saved.add(String(form).toLowerCase());
    trackFormKeys(form);
    const tokens = splitTargetTokens(String(form), pair || undefined)
      .filter((seg) => seg.isWord && seg.word)
      .map((seg) => seg.word)
      .filter((w) => !isTargetStopword(w, pair || undefined));
    for (const token of tokens) trackFormKeys(token);
  }
  return { affectedLower, affectedFolded, affectedStems, crossedMature };
}

function collectMatchedNodes(wordIndex, affectedLower, affectedFolded, affectedStems) {
  const matched = new Set();
  const addFrom = (map, keys) => {
    for (const key of keys) {
      const list = map.get(key);
      if (list) list.forEach((node) => matched.add(node));
    }
  };
  addFrom(wordIndex.byLower, affectedLower);
  addFrom(wordIndex.byFolded, affectedFolded);
  addFrom(wordIndex.byStem, affectedStems);
  addFrom(wordIndex.byStem, affectedFolded);
  return [...matched];
}

function updateWordNodeMastery(nodes, stages, savedSet, pair) {
  let crossedMature = false;
  nodes.forEach((el) => {
    const w = el.dataset.word;
    if (!w) return;
    const mastery = wordMastery(w, stages, savedSet, pair);
    if (!mastery.stage) return;
    el.classList.add('saved');
    const prevStage = el.dataset.stage;
    if ((prevStage === 'mature') !== (mastery.stage === 'mature')) crossedMature = true;
    if (prevStage && prevStage !== mastery.stage) el.classList.remove(`stage-${prevStage}`);
    el.classList.add(`stage-${mastery.stage}`);
    el.dataset.stage = mastery.stage;
    el.classList.toggle('stage-due', mastery.due);
  });
  return crossedMature;
}

export function applySavedWordToProseState(payload = {}, options = {}) {
  const activeState = options.state || null;
  if (!activeState) return;
  const { term, lemma, word, stage = 'new' } = payload;
  const pair = activeState.pair || null;
  const slug = activeState.article?.slug || null;
  const entryMeta = buildEntryMeta(payload);
  const forms = [term, lemma, word].filter(Boolean);

  cacheSavedEntryForms({ term, lemma, word, entryMeta, slug, pair });

  const affected = collectAffectedKeys(forms, activeState, stage, pair);
  const prose = options.prose || $('#prose');
  if (!prose) return;

  const wordIndex = activeState.wordIndex;
  const useIndex = Boolean(wordIndex && wordIndex.prose === prose && prose.isConnected !== false);
  const targetNodes = useIndex
    ? collectMatchedNodes(wordIndex, affected.affectedLower, affected.affectedFolded, affected.affectedStems)
    : $$('.w', prose);

  const invalidateOffsets = typeof options.onInvalidateOffsets === 'function'
    ? options.onInvalidateOffsets
    : () => invalidateSectionOffsets(activeState);
  const hydrateIpa = typeof options.onHydrateIpa === 'function'
    ? options.onHydrateIpa
    : (s, opts) => hydrateInlineIpaCuesForState(s, activeState, opts);
  const hydrateRuby = typeof options.onHydrateRuby === 'function'
    ? options.onHydrateRuby
    : (s, opts) => hydrateInlineRubyAidsForState(s, activeState, opts);

  const nodeCrossed = updateWordNodeMastery(targetNodes, activeState.knownStages, activeState.saved, pair);
  syncSavedFocusButtons(activeState, pair, options.railRoot || null);
  if (!options.prose && (affected.crossedMature || nodeCrossed)) {
    refreshAdaptiveGlosses(activeState, prose, invalidateOffsets);
  }
  if (slug && (!useIndex || entryMeta?.ipa)) {
    const ipaOpts = options.prose
      ? { pair, prose, ...(useIndex ? { nodes: targetNodes } : {}) }
      : (useIndex ? { nodes: targetNodes } : {});
    hydrateIpa(slug, ipaOpts);
  }
  if (slug && (!useIndex || entryMeta?.reading || entryMeta?.hanja)) {
    const rubyOpts = options.prose
      ? { pair, prose, ...(useIndex ? { nodes: targetNodes } : {}) }
      : (useIndex ? { nodes: targetNodes } : {});
    hydrateRuby(slug, rubyOpts);
  }
}

export async function saveWordToDeck(body, options = {}) {
  try {
    const result = await api('/api/word/save', {
      method: 'POST',
      body,
    });
    const fallbackSlug = body?.article_slug || options.state?.article?.slug || null;
    const fallbackPair = options.pair || options.state?.pair || null;
    const rawDetail = options.detail !== undefined
      ? options.detail
      : (body?.term
        ? {
          term: body.term,
          lemma: body.lemma || body.term,
          word: body.term,
          gloss: body.gloss || null,
          pos: body.pos || null,
          reading: body.reading || null,
          hanja: body.hanja || null,
          ipa: body.ipa || null,
          pronunciation_note: body.pronunciation_note || null,
          stage: 'new',
        }
        : null);
    const detail = rawDetail
      ? {
        ...(fallbackSlug ? { slug: fallbackSlug } : {}),
        ...(fallbackPair ? { pair: fallbackPair } : {}),
        ...rawDetail,
      }
      : null;
    if (detail) {
      if (typeof options.onApplied === 'function') {
        options.onApplied(detail);
      } else if (options.state) {
        applySavedWordToProseState(detail, {
          state: options.state,
          onInvalidateOffsets: options.onInvalidateOffsets,
        });
      }
      emitWordSaved(detail);
    }
    options.onSaved?.(result, detail);
    if (typeof options.formatToast === 'function') {
      const msg = options.formatToast(result, detail);
      if (msg) toast(msg, options.toastKind);
    } else if (options.toastMessage) {
      toast(options.toastMessage, options.toastKind);
    }
    refreshDuePill();
    return { saved: true, result, detail };
  } catch (err) {
    logWarn('reader', 'Failed to save word to deck', err, {
      ...(body?.article_slug ? { slug: body.article_slug } : {}),
    });
    toast(err.message, 'err');
    return { saved: false, error: err };
  }
}

async function resolveQuickSaveEntry(word, sentence, slug, pair) {
  const local = localEntry(word, slug, pair ? { pair } : null);
  if (local) return local;
  try {
    const lookupBody = { term: word, sentence: sentence || '', slug: slug || null };
    if (pair?.id) lookupBody.pair = pair.id;
    const looked = await api('/api/word/lookup', { method: 'POST', body: lookupBody });
    return (looked && !looked.error) ? looked : null;
  } catch (err) {
    logWarn('reader', 'Quick-save word lookup failed', err, { slug });
    return null;
  }
}

export async function quickSaveWordAction(wordEl, slug, options = {}) {
  const word = wordEl.dataset.word;
  if (!word) return;
  const getContext = typeof options.getSentenceContext === 'function'
    ? options.getSentenceContext
    : sentenceContextAround;
  const { text: sentence, runs: contextRuns } = getContext(wordEl);
  const pair = options.pair || options.state?.pair || null;
  const entry = await resolveQuickSaveEntry(word, sentence, slug, pair);
  const termToSave = (entry && (entry.display || entry.term)) || word;
  const lemmaToSave = (entry && (entry.lemma || entry.term)) || word.toLowerCase();
  const note = entry ? ([entry.sense, entry.note].filter(Boolean).join('. ') || null) : null;
  await saveWordToDeck({
    term: termToSave,
    lemma: lemmaToSave,
    gloss: entry?.gloss || null,
    pos: entry?.pos || null,
    note,
    reading: entry?.reading || null,
    hanja: entry?.hanja || null,
    ipa: entry?.ipa || null,
    pronunciation_note: entry?.pronunciation_note || null,
    article_slug: slug,
    context: sentence,
    context_runs: contextRuns.length ? contextRuns : null,
  }, {
    detail: {
      term: termToSave,
      lemma: lemmaToSave,
      word,
      slug: slug || null,
      pair: pair || null,
      stage: 'new',
      source: 'reader',
      entry,
    },
    state: options.state,
    onApplied: options.onApplied,
    onInvalidateOffsets: options.onInvalidateOffsets,
    toastMessage: `Saved “${lemmaToSave || word}”`,
    toastKind: 'ok',
  });
}

export function findWordInProse(word, pair = null) {
  const prose = $('#prose');
  if (!prose || !word) return null;
  const p = pair || undefined;
  const targetFolded = foldForCompare(word, p);
  const minStem = minStemLength(p);
  const minSource = minSourceLength(p);
  const targetStem = targetFolded.length >= minSource ? stemWord(word, p) : '';
  const words = $$('.w', prose);
  const exact = words.find((el) => foldForCompare(el.dataset.word, p) === targetFolded);
  if (exact) return exact;
  if (targetStem.length >= minStem || targetFolded.length >= minStem) {
    return words.find((el) => {
      const f = foldForCompare(el.dataset.word, p);
      if (f.length < minSource) return false;
      const s = stemWord(el.dataset.word, p);
      return (targetStem.length >= minStem && s === targetStem)
        || (targetFolded.length >= minStem && s === targetFolded);
    }) || null;
  }
  return null;
}

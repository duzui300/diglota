import { $, $$, announce, escapeHtml, hostOf, safeHttpUrl } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { api, ensureGlossary } from '../lib/api.js';
import { runFocusPreservingAction, setAriaDisabled } from '../lib/busy-action.js';
import { logWarn } from '../lib/diag.js';
import { emitLibraryChanged, emitWordSaved, onReadingModeChanged } from '../lib/events.js';
import { hasOpenOverlay } from '../lib/focus.js';
import {
  applyPrefs,
  prefs,
  refreshDuePill,
  registerRouteCleanup,
  setActiveTab,
  setReaderPair,
} from '../lib/state.js';
import {
  clearReadingModeClasses,
  currentAdaptiveRubyKey,
  syncAdaptiveGlossTriggers,
  syncAdaptiveRubyTriggers,
  syncLanguageLabels,
} from '../components/shell.js';
import {
  pauseReading,
  readAloud,
  reader as speechReader,
  setSpeechPair,
  stopReading,
} from '../lib/speech.js';
import {
  baseName,
  baseTextAttrs,
  ensureLanguagePairDetails,
  getLanguagePair,
  pairLabel,
  proseDirection,
  targetName,
  targetTextAttrs,
} from '../lib/language.js';
import {
  consumeDismissedPopoverAnchor,
  hideSelectionBar,
  lookupWord,
  wireSelectionBar,
} from '../components/overlays.js';
import { downloadShare } from '../modals/modals.js';
import {
  createRubyElement,
  renderBlock,
  renderRail,
  renderSentence,
  sentenceContextAround,
} from './reader/prose-renderer.js';
import {
  applyFocusSaveButtonState,
  applySavedWordToProseState,
  buildProseWordIndex,
  findWordInProse,
  focusSaveButtonState,
  hydrateInlineIpaCuesForState,
  hydrateInlineRubyAidsForState,
  normalizeKnownStages,
  quickSaveWordAction,
} from './reader/vocab-actions.js';
import {
  computeScrollPosition,
  createScrollController,
  invalidateSectionOffsets,
  restoreScroll,
  updateProgressBar,
  wireToc,
} from './reader/scroll-toc.js';
import { createReaderKeydownHandler } from './reader/shortcuts.js';

export function renderPhraseBdi(isTarget, classes, body, p) {
  return isTarget
    ? `<bdi class="${classes}" ${targetTextAttrs(p)}>${body}</bdi>`
    : `<bdi class="en" ${baseTextAttrs(p)}>${body}</bdi>`;
}

export { buildProseWordIndex, renderSentence };

let readerState = null;
let activeScrollCleanup = null;
let readerAbortController = null;
let readerFetchGen = 0;

export function currentReaderProgress(slug) {
  if (!readerState || !readerState.article || readerState.article.slug !== slug) return null;
  const livePos = readerState.scrollRestored ? computeScrollPosition() : null;
  const position = livePos !== null ? livePos : (readerState.lastPosition ?? 0);
  const now = Date.now();
  const seconds = Math.max(0, Math.round((now - readerState.startedAt) / 1000));
  const dwellSeconds = Math.max(0, Math.round((now - (readerState.openedAt ?? readerState.startedAt)) / 1000));
  return {
    position,
    seconds,
    completed: Boolean(readerState.article.progress?.completed_at) || (position >= 0.98 && dwellSeconds >= 3),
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
    emitLibraryChanged();
    if (finished && readerState && readerState.article?.slug === slug) {
      readerState.article.progress = {
        ...(readerState.article.progress || {}),
        completed_at: readerState.article.progress?.completed_at || new Date().toISOString(),
        position,
      };
      const btn = $('#btn-done');
      if (btn) {
        setAriaDisabled(btn, true, { busy: false });
        btn.textContent = 'Finished';
        btn.classList.remove('primary');
      }
    }
  } catch (err) {
    logWarn('reader', 'Failed to save reading progress', err, { slug });
  }
}

export function hydrateInlineIpaCues(slug, options = {}) {
  hydrateInlineIpaCuesForState(slug, readerState, {
    ...options,
    onInvalidateOffsets: () => invalidateSectionOffsets(readerState),
  });
}

export function hydrateInlineRubyAids(slug, options = {}) {
  return hydrateInlineRubyAidsForState(slug, readerState, {
    ...options,
    createRubyElement,
    onSyncAdaptiveRuby: (proseEl) => syncAdaptiveRubyTriggers(proseEl),
    onInvalidateOffsets: () => invalidateSectionOffsets(readerState),
  });
}

export function applySavedWordToProse(payload = {}, options = {}) {
  applySavedWordToProseState(payload, {
    ...options,
    state: options.state || readerState,
    onInvalidateOffsets: () => invalidateSectionOffsets(readerState),
    onHydrateIpa: hydrateInlineIpaCues,
    onHydrateRuby: hydrateInlineRubyAids,
  });
}

export async function quickSaveWord(wordEl, slug, options = {}) {
  return quickSaveWordAction(wordEl, slug, {
    ...options,
    state: options.state || readerState,
    getSentenceContext: sentenceContextAround,
    onApplied: (detail) => applySavedWordToProse(detail),
  });
}

const ADAPTIVE_RUBY_KINDS = ['furigana', 'pinyin', 'hanja'];

function renderFocusVocabItem(f, langDir, alreadySaved) {
  const btn = focusSaveButtonState(f.es, alreadySaved);
  return `
      <div class="vocab-item">
        <div class="vocab-body">
          <div class="vocab-line"><span class="t" ${langDir}>${escapeHtml(f.es)}</span>${f.reading ? ` <span class="reading-aid vocab-reading">(${escapeHtml(f.reading)})</span>` : ''}${f.hanja ? ` <span class="reading-aid vocab-hanja">(${escapeHtml(f.hanja)})</span>` : ''} <span class="g">${escapeHtml(f.en || '')}</span></div>
        </div>
        <button type="button" class="btn ghost xs add" title="${escapeHtml(btn.title)}" aria-label="${escapeHtml(btn.ariaLabel)}" data-save-term="${escapeHtml(f.es)}" data-save-gloss="${escapeHtml(f.en || '')}"${f.reading ? ` data-save-reading="${escapeHtml(f.reading)}"` : ''}${f.hanja ? ` data-save-hanja="${escapeHtml(f.hanja)}"` : ''}${btn.disabled ? ' aria-disabled="true"' : ''}>${escapeHtml(btn.text)}</button>
      </div>`;
}

function setAidPeek(el, expanded) {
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

function toggleAidPeek(el) {
  if (!el) return false;
  const isOpen = Boolean(el.classList?.contains?.('aid-peek') || el.classList?.contains?.('gloss-peek'));
  return setAidPeek(el, !isOpen);
}

function dismissAllAidPeeks(prose, { except = null } = {}) {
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

function rubyKindForElement(rubyEl) {
  if (!rubyEl) return '';
  if (rubyEl.dataset?.aidKind) return rubyEl.dataset.aidKind;
  for (const kind of ADAPTIVE_RUBY_KINDS) {
    if (rubyEl.classList?.contains?.(`aid-${kind}`)) return kind;
  }
  return '';
}

function isAdaptiveRubyKindActive(kind) {
  if (!kind || typeof document === 'undefined') return false;
  return Boolean(document.body?.classList?.contains?.(`aid-${kind}-adaptive`));
}

function hasHiddenAdaptiveRuby(wordEl) {
  if (!wordEl || !wordEl.classList?.contains?.('stage-mature')) return false;
  if (wordEl.classList?.contains?.('aid-peek')) return false;
  const ruby = wordEl.querySelector?.('ruby');
  const kind = rubyKindForElement(ruby);
  return isAdaptiveRubyKindActive(kind);
}

function openWordLookup(wordEl, slug, pair) {
  const word = wordEl.dataset.word;
  if (!word) return;
  if (speechReader.active) pauseReading();
  const { text: sentence, runs: contextRuns } = sentenceContextAround(wordEl);
  lookupWord(word, sentence, slug, wordEl, readerState.saved, {
    onSaved: applySavedWordToProse,
    pair,
    contextRuns,
  });
}

function wireProseInteractions(prose, slug, pair) {
  let lastPointerType = '';

  prose.addEventListener('pointerdown', (event) => {
    lastPointerType = event?.pointerType || '';
  });

  prose.addEventListener('touchstart', () => {
    lastPointerType = 'touch';
  }, { passive: true });

  prose.addEventListener('click', (event) => {
    const pointerType = event?.pointerType || lastPointerType;
    lastPointerType = '';
    const isTouch = pointerType === 'touch' || pointerType === 'pen';

    const playBtn = event.target.closest('.sent-play');
    if (playBtn) {
      event.preventDefault();
      event.stopPropagation();
      const sent = playBtn.closest('.sent');
      if (sent) readAloud(sent);
      return;
    }
    const glossEl = event.target.closest('.gloss.gloss-known');
    if (glossEl && document.body?.classList?.contains?.('gloss-adaptive')) {
      event.preventDefault();
      toggleAidPeek(glossEl);
      return;
    }
    const baseRuby = event.target.closest('.en ruby');
    if (baseRuby && isAdaptiveRubyKindActive(rubyKindForElement(baseRuby))) {
      event.preventDefault();
      toggleAidPeek(baseRuby);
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
    if (!wordEl || !wordEl.dataset.word) return;
    if (event.shiftKey) {
      event.preventDefault();
      quickSaveWord(wordEl, slug);
      return;
    }
    if (window.getSelection()?.toString().trim()) return;
    if (consumeDismissedPopoverAnchor(wordEl)) return;
    if (isTouch && hasHiddenAdaptiveRuby(wordEl)) {
      event.preventDefault();
      dismissAllAidPeeks(prose, { except: wordEl });
      setAidPeek(wordEl, true);
      return;
    }
    openWordLookup(wordEl, slug, pair);
  });

  prose.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const glossEl = event.target.closest('.gloss.gloss-known');
    if (glossEl && document.body?.classList?.contains?.('gloss-adaptive')) {
      event.preventDefault();
      toggleAidPeek(glossEl);
      return;
    }
    const baseRuby = event.target.closest('.en ruby');
    if (baseRuby && isAdaptiveRubyKindActive(rubyKindForElement(baseRuby))) {
      event.preventDefault();
      toggleAidPeek(baseRuby);
      return;
    }
    const wordEl = event.target.closest('.w');
    if (!wordEl || !wordEl.dataset.word) return;
    event.preventDefault();
    if (event.shiftKey && event.key === 'Enter') {
      quickSaveWord(wordEl, slug);
      return;
    }
    openWordLookup(wordEl, slug, pair);
  });
}

function wireRailAndActions(slug, pair) {
  $$('.rail [data-save-term]').forEach((button) => button.addEventListener('click', (event) => {
    event.stopPropagation();
    let saved = false;
    runFocusPreservingAction(button, async () => {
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
        saved = true;
        if (term) {
          applySavedWordToProse({ term, lemma: term, word: term, stage: 'new' });
          emitWordSaved({ term, lemma: term, word: term, stage: 'new' });
        }
        applyFocusSaveButtonState(button, term, true);
        toast(`Saved “${term}”. Your deck now holds ${result.total} words.`);
        refreshDuePill();
      } catch (err) { toast(err.message, 'err'); }
    }, { keepDisabled: () => saved });
  }));

  $$('[data-look]', $('#view')).forEach((chip) => chip.addEventListener('click', () => {
    const matchEl = findWordInProse(chip.dataset.look, readerState?.pair || null);
    const ctx = matchEl ? sentenceContextAround(matchEl) : { text: '', runs: [] };
    lookupWord(chip.dataset.look, ctx.text, slug, chip, readerState.saved, {
      onSaved: applySavedWordToProse,
      pair,
      contextRuns: ctx.runs,
    });
  }));

  $('#btn-done').addEventListener('click', () => {
    const btn = $('#btn-done');
    let finished = false;
    runFocusPreservingAction(btn, async () => {
      try {
        await api(`/api/article/${encodeURIComponent(slug)}/progress`, {
          method: 'POST',
          body: { completed: true, position: 1 },
        });
        finished = true;
        if (readerState) {
          readerState.lastPosition = 1;
          readerState.article.progress = {
            ...(readerState.article.progress || {}),
            completed_at: new Date().toISOString(),
            position: 1,
          };
        }
        emitLibraryChanged();
        btn.textContent = 'Finished';
        btn.classList.remove('primary');
        toast('Marked as finished', 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    }, { keepDisabled: () => finished });
  });

  $('#btn-share').addEventListener('click', () => downloadShare(slug));
}

function wireReader(article, pair = null) {
  const slug = article.slug;
  const prose = $('#prose');
  if (readerState) readerState.wordIndex = buildProseWordIndex(prose, pair);
  if (prose && prose.dataset?.adaptiveRubyKey !== currentAdaptiveRubyKey()) {
    syncAdaptiveRubyTriggers(prose);
  }
  if (prose) syncAdaptiveGlossTriggers(prose);

  wireProseInteractions(prose, slug, pair);
  wireRailAndActions(slug, pair);
  wireSelectionBar(slug, pair);
  wireToc(article, readerState);

  if (activeScrollCleanup) {
    activeScrollCleanup();
    activeScrollCleanup = null;
  }

  const scrollCtl = createScrollController({
    getReaderState: () => readerState,
    slug,
    onAutoSave: saveProgress,
  });

  const handleReadingModeChanged = (event) => {
    const mode = event?.detail?.readingMode || prefs.readingMode;
    prose.setAttribute('dir', proseDirection(mode, pair || undefined));
  };
  const handleReaderKeydown = createReaderKeydownHandler({ pair });
  const handlePeekDismissKeydown = (event) => {
    if (event?.key !== 'Escape' || hasOpenOverlay()) return;
    if (dismissAllAidPeeks(prose)) {
      event.preventDefault?.();
    }
  };
  const handlePeekOutsideClick = (event) => {
    const target = event?.target || null;
    if (!target) return;
    const interactivePeek = target.closest?.('.aid-peek, .gloss-peek');
    dismissAllAidPeeks(prose, { except: interactivePeek });
  };

  // Sync #prose dir when diglota:reading-mode-changed fires.
  const unsubscribeReadingMode = onReadingModeChanged(handleReadingModeChanged);
  document.addEventListener?.('keydown', handleReaderKeydown);
  document.addEventListener?.('keydown', handlePeekDismissKeydown);
  document.addEventListener?.('click', handlePeekOutsideClick);
  window.addEventListener('scroll', scrollCtl.onScroll, { passive: true });

  const detachListeners = () => {
    scrollCtl.cancelScrollFrame();
    scrollCtl.cleanupToc();
    unsubscribeReadingMode();
    document.removeEventListener?.('keydown', handleReaderKeydown);
    document.removeEventListener?.('keydown', handlePeekDismissKeydown);
    document.removeEventListener?.('click', handlePeekOutsideClick);
    window.removeEventListener('scroll', scrollCtl.onScroll);
    if (readerState) readerState.wordIndex = null;
  };

  const unregister = registerRouteCleanup(() => {
    detachListeners();
    saveProgress(slug, false);
    stopReading({ announceStatus: false });
    setSpeechPair(null);
    setReaderPair(null);
    syncLanguageLabels();
    applyPrefs();
    hideSelectionBar();
    activeScrollCleanup = null;
  });

  activeScrollCleanup = () => {
    detachListeners();
    unregister();
  };
}

function syncReaderModeLabels(articlePair) {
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
  let articlePair;
  try {
    article = await api(
      `/api/article/${encodeURIComponent(slug)}`,
      controller ? { signal: controller.signal } : {},
    );
    if (gen !== readerFetchGen) return;
    articlePair = await ensureLanguagePairDetails(article.language_pair, api);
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
  const isCrossPair = Boolean(
    article.language_pair
    && String(articlePair.id || '').toLowerCase() !== String(globalPair.id || '').toLowerCase(),
  );
  const knownStages = normalizeKnownStages(article.known_stages);
  const savedSet = new Set((article.known || []).map((w) => String(w).toLowerCase()));
  const mountTime = Date.now();
  readerState = {
    article,
    pair: articlePair,
    openedAt: mountTime,
    startedAt: mountTime,
    saved: savedSet,
    knownStages,
    lastPosition: Number(progress.position || 0),
    scrollRestored: false,
  };
  setSpeechPair(articlePair);
  setReaderPair(articlePair);
  syncReaderModeLabels(articlePair);
  clearReadingModeClasses();
  applyPrefs();

  const blocks = article.blocks.map((block, index) => renderBlock(block, index, knownStages, savedSet, articlePair)).join('');
  const rail = renderRail(article, articlePair, knownStages, savedSet, { renderFocusItem: renderFocusVocabItem });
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
        <div class="prose" id="prose" dir="${proseDirection(prefs.readingMode, articlePair)}" data-adaptive-ruby-key="${escapeHtml(currentAdaptiveRubyKey())}">${blocks}</div>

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
      hydrateInlineRubyAids(slug);
    })
    .catch((err) => {
      logWarn('reader', 'Failed to hydrate reader cues', err, { slug });
    });
  restoreScroll(readerState, progress.position);
  updateProgressBar(readerState);
}

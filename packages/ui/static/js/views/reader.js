import { $, $$, announce, escapeHtml, hostOf, safeHttpUrl } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { ensureGlossary } from '../lib/glossary-cache.js';
import { runFocusPreservingAction, setAriaDisabled } from '../lib/busy-action.js';
import { logWarn } from '../lib/diag.js';
import { emitLibraryChanged, onReadingModeChanged } from '../lib/events.js';
import { hasOpenOverlay } from '../lib/focus.js';
import { createRouteFetchGuard } from '../lib/route-fetch.js';
import {
  applyPrefs,
  prefs,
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
  registeredReadingAidIds,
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
  defaultFocusItemHtml,
  isAdaptiveRubyActive,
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
  hydrateInlineIpaCuesForState,
  hydrateInlineRubyAidsForState,
  normalizeKnownStages,
  quickSaveWordAction,
  saveWordToDeck,
} from './reader/vocab-actions.js';
import {
  computeScrollPosition,
  createScrollController,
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
const readerFetch = createRouteFetchGuard();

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
  hydrateInlineIpaCuesForState(slug, readerState, options);
}

export function applySavedWordToProse(payload = {}, options = {}) {
  applySavedWordToProseState(payload, { ...options, state: options.state || readerState });
}

export async function quickSaveWord(wordEl, slug, options = {}) {
  return quickSaveWordAction(wordEl, slug, { ...options, state: options.state || readerState });
}

const AID_CLASS_RE = /^aid-([a-z0-9_-]+)$/i;
const NON_AID_ID_CLASSES = new Set(['peek', 'inline', 'inline-full', 'inline-bare']);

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

function rubyKindForElement(el) {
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
  return '';
}

function hasHiddenAdaptiveRuby(wordEl) {
  if (!wordEl || !wordEl.classList?.contains?.('stage-mature')) return false;
  if (wordEl.classList?.contains?.('aid-peek')) return false;
  const inlineKind = wordEl.dataset?.aidKind || '';
  if (inlineKind && isAdaptiveRubyActive(inlineKind)) return true;
  const ruby = wordEl.querySelector?.('ruby');
  const kind = rubyKindForElement(ruby);
  return isAdaptiveRubyActive(kind);
}

function openWordLookup(wordEl, slug, pair) {
  const word = wordEl.dataset.word;
  if (!word) return;
  if (speechReader.engaged) pauseReading();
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
    if (baseRuby && isAdaptiveRubyActive(rubyKindForElement(baseRuby))) {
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
    if (baseRuby && isAdaptiveRubyActive(rubyKindForElement(baseRuby))) {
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
      const term = button.dataset.saveTerm;
      const res = await saveWordToDeck({
        term,
        gloss: button.dataset.saveGloss || null,
        reading: button.dataset.saveReading || null,
        hanja: button.dataset.saveHanja || null,
        article_slug: slug,
      }, {
        detail: term ? { term, lemma: term, word: term, stage: 'new' } : null,
        onApplied: (detail) => applySavedWordToProse(detail),
        onSaved: () => applyFocusSaveButtonState(button, term, true),
        formatToast: (result) => `Saved “${term}”. Your deck now holds ${result.total} words.`,
      });
      saved = res.saved;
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

function initReaderState(article, articlePair) {
  const progress = article.progress || {};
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
  return { progress, knownStages, savedSet };
}

function buildArticleHeaderHtml(article, articlePair, globalPair) {
  const isCrossPair = Boolean(
    article.language_pair
    && String(articlePair.id || '').toLowerCase() !== String(globalPair.id || '').toLowerCase(),
  );
  const coverage = article.coverage || {};
  const text = coverage.text || {};
  const knownPct = Math.round((text.token_ratio || 0) * 100);
  const langLabel = targetName(articlePair);
  const safeArticleUrl = safeHttpUrl(article.url);
  const ratio = Math.round((article.stats?.target_ratio ?? article.stats?.spanish_ratio ?? 0) * 100);
  const crossPairBadge = isCrossPair
    ? `<span class="chip accent" data-reader-pair="${escapeHtml(articlePair.id)}" title="Reading in ${escapeHtml(pairLabel(articlePair))} while your active pair remains ${escapeHtml(pairLabel(globalPair))}">${escapeHtml(pairLabel(articlePair))}</span>`
    : '';
  const unknownChipAttrs = targetTextAttrs(articlePair);
  const unknownWordsHtml = (text.unknown || []).length
    ? `<div class="unknown-words"><span class="muted">New to you</span>
              ${text.unknown.slice(0, 10).map((word) => `<button type="button" class="chip" ${unknownChipAttrs} data-look="${escapeHtml(word)}">${escapeHtml(word)}</button>`).join('')}
            </div>`
    : '';
  const coverageHtml = text.types && knownPct > 0
    ? `<div class="coverage-line band-${escapeHtml(coverage.band || '')}">
            <strong>${knownPct}%</strong> of the ${escapeHtml(langLabel)} words here are already in your deck.
            ${escapeHtml(coverage.advice || '')}
            ${unknownWordsHtml}
          </div>`
    : '';

  return `<div class="article-head">
          <h1 dir="auto">${escapeHtml(article.title)}</h1>
          ${article.author ? `<div class="byline" dir="auto">${escapeHtml(article.author)}</div>` : ''}
          <div class="source">
            ${crossPairBadge}
            ${safeArticleUrl ? `<a href="${escapeHtml(safeArticleUrl)}" target="_blank" rel="noopener">${escapeHtml(hostOf(safeArticleUrl))}</a>` : ''}
            <span>${article.stats.words} words</span>
            <span>${ratio}% ${escapeHtml(langLabel)}</span>
          </div>
          ${coverageHtml}
        </div>`;
}

function buildArticleFooterHtml({ isFinished, next }) {
  const nextLink = next
    ? `<a class="btn" id="btn-next-lesson" href="#/read/${encodeURIComponent(next.slug)}" title="${escapeHtml(next.title)}">Next lesson →</a>`
    : '<a class="btn" id="btn-next-lesson" href="#/library">Back to library</a>';
  return `<div class="article-foot">
          <div class="row article-foot-actions">
            <button type="button" class="btn ${isFinished ? '' : 'primary'}" id="btn-done" ${isFinished ? 'disabled' : ''}>
              ${isFinished ? 'Finished' : 'Mark as finished'}
            </button>
            ${nextLink}
            <span class="spacer"></span>
            <button type="button" class="btn ghost sm" id="btn-share"
                    title="Download this lesson as a Markdown file">Export .md</button>
          </div>
        </div>`;
}

export async function viewReader(slug) {
  setActiveTab('library');
  const view = $('#view');
  view.className = 'view';
  view.innerHTML = '<div class="empty" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Loading article…</span></div>';
  announce('Loading article…');

  const glossaryReady = ensureGlossary(slug).catch((err) => {
    logWarn('reader', 'Failed to preload glossary for reader', err, { slug });
  });

  const result = await readerFetch.run(async ({ signal, isCurrent }) => {
    const loadedArticle = await api(`/api/article/${encodeURIComponent(slug)}`, signal ? { signal } : {});
    if (!isCurrent()) return null;
    const loadedPair = await ensureLanguagePairDetails(loadedArticle.language_pair, api);
    return { article: loadedArticle, articlePair: loadedPair };
  }, {
    busyEl: view,
    registerCleanup: true,
    onError: (err) => {
      view.innerHTML = `<div class="empty"><h1>Could not open that article</h1><p>${escapeHtml(err.message)}</p></div>`;
    },
  });
  if (result.aborted || result.error || !result.value) return;
  const { article, articlePair } = result.value;
  const { progress, knownStages, savedSet } = initReaderState(article, articlePair);

  const blocks = article.blocks.map((block, index) => renderBlock(block, index, knownStages, savedSet, articlePair)).join('');
  const rail = renderRail(article, articlePair, knownStages, savedSet, { renderFocusItem: defaultFocusItemHtml });
  const headerHtml = buildArticleHeaderHtml(article, articlePair, getLanguagePair());
  const footerHtml = buildArticleFooterHtml({ isFinished: Boolean(progress.completed_at), next: article.next_lesson || null });

  view.innerHTML = `
    <div class="reader-wrap ${rail ? 'has-rail' : ''}">
      <div class="article">
        ${headerHtml}
        <div class="prose" id="prose" dir="${proseDirection(prefs.readingMode, articlePair)}" data-adaptive-ruby-key="${escapeHtml(currentAdaptiveRubyKey())}">${blocks}</div>
        ${footerHtml}
      </div>
      ${rail}
    </div>`;

  wireReader(article, articlePair);
  glossaryReady
    .then(() => {
      if (!result.isCurrent()) return;
      hydrateInlineIpaCuesForState(slug, readerState);
      hydrateInlineRubyAidsForState(slug, readerState);
    })
    .catch((err) => {
      logWarn('reader', 'Failed to hydrate reader cues', err, { slug });
    });
  restoreScroll(readerState, progress.position);
  updateProgressBar(readerState);
}

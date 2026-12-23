import { $, $$, announce, escapeHtml, hostOf, safeHttpUrl, toast } from '../lib/dom.js';
import { api, ensureGlossary } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { emitLibraryChanged, emitWordSaved, onReadingModeChanged } from '../lib/events.js';
import {
  applyPrefs,
  prefs,
  refreshDuePill,
  registerRouteCleanup,
  setActiveTab,
} from '../lib/state.js';
import { clearReadingModeClasses, syncLanguageLabels } from '../components/shell.js';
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
  renderBlock,
  renderRail,
  renderSentence,
  sentenceContextAround,
} from './reader/prose-renderer.js';
import {
  applySavedWordToProseState,
  buildProseWordIndex,
  findWordInProse,
  hydrateInlineIpaCuesForState,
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
    emitLibraryChanged();
    if (finished && readerState && readerState.article?.slug === slug) {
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

export function applySavedWordToProse(payload = {}, options = {}) {
  applySavedWordToProseState(payload, {
    ...options,
    state: options.state || readerState,
    onInvalidateOffsets: () => invalidateSectionOffsets(readerState),
    onHydrateIpa: hydrateInlineIpaCues,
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

function renderFocusVocabItem(f, langDir, alreadySaved) {
  return `
      <div class="vocab-item">
        <div class="vocab-body">
          <div class="vocab-line"><span class="t" ${langDir}>${escapeHtml(f.es)}</span>${f.reading ? ` <span class="reading-aid vocab-reading">(${escapeHtml(f.reading)})</span>` : ''}${f.hanja ? ` <span class="reading-aid vocab-hanja">(${escapeHtml(f.hanja)})</span>` : ''} <span class="g">${escapeHtml(f.en || '')}</span></div>
        </div>
        <button type="button" class="btn ghost xs add" title="Save to your deck" aria-label="Save ${escapeHtml(f.es)} to your deck" data-save-term="${escapeHtml(f.es)}" data-save-gloss="${escapeHtml(f.en || '')}"${f.reading ? ` data-save-reading="${escapeHtml(f.reading)}"` : ''}${f.hanja ? ` data-save-hanja="${escapeHtml(f.hanja)}"` : ''}${alreadySaved ? ' disabled' : ''}>${alreadySaved ? 'Saved' : 'Save'}</button>
      </div>`;
}

function toggleGlossPeek(glossEl) {
  const expanded = glossEl.classList.toggle('gloss-peek');
  glossEl.setAttribute('aria-expanded', String(expanded));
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
      toggleGlossPeek(glossEl);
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
    openWordLookup(wordEl, slug, pair);
  });

  prose.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const glossEl = event.target.closest('.gloss.gloss-known');
    if (glossEl) {
      event.preventDefault();
      toggleGlossPeek(glossEl);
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
    const matchEl = findWordInProse(chip.dataset.look, readerState?.pair || null);
    const ctx = matchEl ? sentenceContextAround(matchEl) : { text: '', runs: [] };
    lookupWord(chip.dataset.look, ctx.text, slug, chip, readerState.saved, {
      onSaved: applySavedWordToProse,
      pair,
      contextRuns: ctx.runs,
    });
  }));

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
      emitLibraryChanged();
      btn.textContent = 'Finished';
      btn.classList.remove('primary');
      toast('Marked as finished', 'ok');
    } catch (err) {
      btn.disabled = false;
      toast(err.message, 'err');
    }
  });

  $('#btn-share').addEventListener('click', () => downloadShare(slug));
}

function wireReader(article, pair = null) {
  const slug = article.slug;
  const prose = $('#prose');
  if (readerState) readerState.wordIndex = buildProseWordIndex(prose, pair);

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

  // Sync #prose dir when diglota:reading-mode-changed fires.
  const unsubscribeReadingMode = onReadingModeChanged(handleReadingModeChanged);
  document.addEventListener?.('keydown', handleReaderKeydown);
  window.addEventListener('scroll', scrollCtl.onScroll, { passive: true });

  const detachListeners = () => {
    scrollCtl.cancelScrollFrame();
    scrollCtl.cleanupToc();
    unsubscribeReadingMode();
    document.removeEventListener?.('keydown', handleReaderKeydown);
    window.removeEventListener('scroll', scrollCtl.onScroll);
    if (readerState) readerState.wordIndex = null;
  };

  const unregister = registerRouteCleanup(() => {
    detachListeners();
    saveProgress(slug, false);
    stopReading({ announceStatus: false });
    setSpeechPair(null);
    syncLanguageLabels();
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
  restoreScroll(readerState, progress.position);
  updateProgressBar(readerState);
}

import { $, $$, escapeHtml, extractSelectionPlainText, toast } from './lib/dom.js';
import { installGlobalErrorHandlers } from './lib/diag.js';
import {
  activeReadingAids,
  baseCode,
  baseName,
  dictionaryForm,
  pairLabel,
  syncLanguageLabels,
  targetCode,
  targetName,
} from './lib/language.js';
import {
  applyPrefs,
  getReadingAidMode,
  prefs,
  refreshDuePill,
  runRouteCleanups,
  savePref,
  setReadingAidMode,
  statusInfo,
  switchLanguagePair,
} from './lib/state.js';
import { invalidateImportOptions } from './components/import-controls.js';
import {
  initSpeech,
  reader,
  refreshVoices,
  speak,
  stepReadRate,
  stepReading,
  stopReading,
  syncTtsConfig,
  toggleReading,
} from './lib/speech.js';
import {
  closeModal,
  closePopover,
  focusSelectionBar,
  hideSelectionBar,
  initOverlays,
} from './components/overlays.js';
import {
  closePalette,
  invalidatePaletteCache,
  isPaletteOpen,
  openPalette,
  openShortcutsModal,
} from './components/palette.js';
import { closeActivity, connectJobStream, initJobs, loadJobs, onJobUpdate } from './components/jobs.js';
import { invalidateLibraryCache, viewLibrary } from './views/library.js';
import { currentReaderProgress, saveProgress, viewReader } from './views/reader.js';
import {
  currentReviewCard,
  gradeCard,
  isReviewRevealed,
  revealCard,
  undoLastReview,
  viewCards,
  viewReview,
} from './views/review.js';
import { viewStats } from './views/stats.js';
import { openImport, openSettings } from './modals/modals.js';

window.dictionaryForm = dictionaryForm;

function syncRouteTitleAndFocus(path, isReading) {
  const view = $('#view');
  const h1 = view ? $('h1', view) : null;
  const headingText = h1 ? h1.textContent.trim() : '';

  if (isReading) {
    document.title = headingText ? `${headingText} — Diglota` : 'Reader — Diglota';
  } else if (path === 'review') {
    document.title = 'Review — Diglota';
  } else if (path === 'cards') {
    document.title = 'Saved words — Diglota';
  } else if (path === 'stats') {
    document.title = 'Progress — Diglota';
  } else {
    document.title = 'Library — Diglota';
  }

  if (!view) return;
  const active = document.activeElement;
  if (active && active !== view && view.contains(active)) return;
  if (h1) {
    if (!h1.hasAttribute('tabindex')) h1.setAttribute('tabindex', '-1');
    try { h1.focus({ preventScroll: true }); } catch { h1.focus(); }
  } else if (active !== view) {
    try { view.focus({ preventScroll: true }); } catch { view.focus(); }
  }
}

async function route() {
  runRouteCleanups();
  if (isPaletteOpen()) closePalette({ restore: false });
  closePopover({ restore: false });
  closeActivity({ restore: false });
  hideSelectionBar();
  const hash = location.hash || '#/library';
  const [, path, param] = hash.match(/^#\/([^/]*)\/?(.*)$/) || [, 'library', ''];
  const isReading = path === 'read' && Boolean(param);
  document.body.classList.toggle('is-reading', isReading);
  if (!isReading) stopReading();
  window.scrollTo({ top: 0 });
  try {
    if (isReading) {
      await viewReader(decodeURIComponent(param));
    } else if (path === 'review') {
      await viewReview();
    } else if (path === 'cards') {
      await viewCards();
    } else if (path === 'stats') {
      await viewStats();
    } else {
      await viewLibrary();
    }
    syncRouteTitleAndFocus(path, isReading);
  } catch (err) {
    $('#view').innerHTML = `<div class="empty"><h3>Something went wrong</h3><p>${escapeHtml(err.message)}</p></div>`;
    document.title = 'Error — Diglota';
    const view = $('#view');
    if (view) {
      try { view.focus({ preventScroll: true }); } catch { view.focus(); }
    }
  }
}

window.addEventListener('hashchange', () => {
  if (location.hash === '#view') return;
  route();
});

const skipLink = $('a.skip');
if (skipLink) {
  skipLink.addEventListener('click', (event) => {
    event.preventDefault();
    const view = $('#view');
    if (view) {
      try { view.focus({ preventScroll: false }); } catch { view.focus(); }
    }
  });
}

onJobUpdate((job, { justSettled }) => {
  if (justSettled && job.status === 'done' && job.kind === 'import') {
    invalidateLibraryCache();
    invalidatePaletteCache();
    if (location.hash === '' || location.hash === '#/library') {
      viewLibrary({ backgroundRefresh: true });
    }
  }
});

const INTERACTIVE_SPACE_SELECTOR = [
  'button',
  'a',
  'summary',
  '[role="button"]',
  '[role="tab"]',
  '[role="link"]',
  '[role="menuitem"]',
  '[role="checkbox"]',
  '[role="radio"]',
  '[role="switch"]',
  '[role="option"]',
].join(', ');

function isInteractiveSpaceTarget(target) {
  if (!target || typeof target.closest !== 'function') return false;
  return Boolean(target.closest(INTERACTIVE_SPACE_SELECTOR));
}

document.addEventListener('keydown', (event) => {
  if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k') {
    event.preventDefault();
    if (isPaletteOpen()) closePalette(); else openPalette();
    return;
  }

  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName)
    || Boolean(event.target && event.target.isContentEditable);

  if (event.key === 'Escape') {
    if (isPaletteOpen()) { closePalette(); return; }
    if (!$('#modal').hidden) { closeModal(); return; }
    if (!$('#popover').hidden) { closePopover(); return; }
    if (!$('#selection-bar').hidden) { hideSelectionBar(); return; }
    if (!$('#activity').hidden) { closeActivity(); return; }
    if (reader.active || reader.paused) { stopReading(); return; }
  }

  if ((event.shiftKey && event.key === 'F10')
    || (event.altKey && !event.ctrlKey && !event.metaKey && event.key.toLowerCase() === 'a')) {
    if (focusSelectionBar()) {
      event.preventDefault();
      return;
    }
  }

  if (location.hash.startsWith('#/review')
    && event.altKey && !event.ctrlKey && !event.metaKey
    && (event.key.toLowerCase() === 's' || event.code === 'KeyS')
    && !isPaletteOpen() && $('#modal').hidden && prefs.shortcutsEnabled) {
    const card = currentReviewCard();
    if (card) {
      event.preventDefault();
      speak(card.term, 'target');
      return;
    }
  }

  if (typing || isPaletteOpen() || !$('#modal').hidden) return;
  if (!prefs.shortcutsEnabled || event.ctrlKey || event.metaKey || event.altKey) return;

  if (event.key === '?') {
    event.preventDefault();
    openShortcutsModal();
    return;
  }

  if (location.hash.startsWith('#/review')) {
    if (event.key === ' ') {
      if (!isInteractiveSpaceTarget(event.target) && !isReviewRevealed() && currentReviewCard()) {
        event.preventDefault();
        revealCard();
      }
      return;
    }
    if (['1', '2', '3', '4'].includes(event.key) && isReviewRevealed()) {
      event.preventDefault();
      gradeCard(['again', 'hard', 'good', 'easy'][+event.key - 1]);
      return;
    }
    if (event.key.toLowerCase() === 's') {
      const card = currentReviewCard();
      if (card) speak(card.term);
      return;
    }
    if (event.key.toLowerCase() === 'z') {
      event.preventDefault();
      undoLastReview();
      return;
    }
  }

  if (location.hash.startsWith('#/read/')) {
    const langLabel = targetName();
    const baseLabel = baseName();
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
      if (plain) speak(plain, 'auto');
      return;
    }
    if (reader.active || reader.paused) {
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
  }
});

$$('#seg-reading-mode [data-reading-mode]').forEach((button) => {
  button.addEventListener('click', () => savePref('readingMode', button.dataset.readingMode));
});
$$('#seg-gloss-mode [data-gloss-mode]').forEach((button) => {
  button.addEventListener('click', () => {
    if (prefs.readingMode === 'target') return;
    savePref('glossMode', button.dataset.glossMode);
  });
});

const AID_MODE_LABELS = {
  adaptive: 'Auto',
  all: 'All',
  off: 'Off',
  on: 'On',
};

function renderReaderAids() {
  const host = $('#reader-aids');
  if (!host) return;
  const aids = activeReadingAids();
  if (!aids.length) {
    host.hidden = true;
    host.innerHTML = '';
    return;
  }
  host.hidden = false;
  host.innerHTML = aids.map((aid) => {
    const label = escapeHtml(aid.label);
    const aidId = escapeHtml(aid.id);
    const aidLang = escapeHtml(aid.lang || '');
    if (aid.kind === 'phonetic') {
      return `<button type="button" class="btn ghost sm reader-aid-toggle" data-aid-toggle="${aidId}" data-aid-lang="${aidLang}" aria-pressed="false" title="Toggle inline ${label} pronunciation cues">${label}</button>`;
    }
    const buttons = aid.modes.map((mode) => {
      const m = escapeHtml(mode);
      const text = escapeHtml(AID_MODE_LABELS[mode] || mode);
      return `<button type="button" data-aid-id="${aidId}" data-aid-lang="${aidLang}" data-aid-mode="${m}">${text}</button>`;
    }).join('');
    return `<div class="reader-aid-group" data-aid-group="${aidId}">
      <span class="reader-aid-label">${label}</span>
      <div class="reader-seg" role="group" aria-label="${label} reading aid">${buttons}</div>
    </div>`;
  }).join('');
}

const readerAidsHost = $('#reader-aids');
if (readerAidsHost) {
  readerAidsHost.addEventListener('click', (event) => {
    const segBtn = event.target.closest('[data-aid-mode]');
    if (segBtn) {
      const aid = activeReadingAids().find(
        (item) => item.id === segBtn.dataset.aidId && (item.lang || '') === (segBtn.dataset.aidLang || ''),
      );
      if (aid) setReadingAidMode(aid, segBtn.dataset.aidMode);
      return;
    }
    const toggleBtn = event.target.closest('[data-aid-toggle]');
    if (toggleBtn) {
      const aid = activeReadingAids().find(
        (item) => item.id === toggleBtn.dataset.aidToggle && (item.lang || '') === (toggleBtn.dataset.aidLang || ''),
      );
      if (aid) {
        const next = getReadingAidMode(aid) === 'on' ? 'off' : 'on';
        setReadingAidMode(aid, next);
      }
    }
  });
}

function syncElementHeight(selector, cssVar) {
  const el = $(selector);
  if (!el) return;
  const h = Math.round(el.getBoundingClientRect().height);
  if (h > 0) document.documentElement.style.setProperty(cssVar, `${h}px`);
}

function syncTopbarHeight() {
  syncElementHeight('.topbar', '--topbar-h');
}

function syncBarHeights() {
  syncTopbarHeight();
  syncElementHeight('#reader-bar', '--reader-bar-h');
  syncElementHeight('#read-player', '--read-player-h');
}

window.addEventListener('resize', syncBarHeights);
if (typeof ResizeObserver !== 'undefined') {
  const barTargets = [
    ['.topbar', '--topbar-h'],
    ['#reader-bar', '--reader-bar-h'],
    ['#read-player', '--read-player-h'],
  ];
  const barObserver = new ResizeObserver((entries) => {
    for (const entry of entries) {
      const target = entry.target;
      const match = barTargets.find(([sel]) => $(sel) === target);
      if (match) syncElementHeight(match[0], match[1]);
    }
  });
  for (const [sel] of barTargets) {
    const el = $(sel);
    if (el) barObserver.observe(el);
  }
}
syncBarHeights();
$('#font-up').addEventListener('click', () => savePref('size', Math.min(prefs.size + 1, 26)));
$('#font-down').addEventListener('click', () => savePref('size', Math.max(prefs.size - 1, 15)));
$('#btn-import').addEventListener('click', () => openImport());
$('#btn-settings').addEventListener('click', openSettings);

const pairBase = $('#pair-base');
const pairTarget = $('#pair-target');
const pairSwap = $('#pair-swap');

async function performPairSwitch(nextPair) {
  const controls = [pairBase, pairTarget, pairSwap].filter(Boolean);
  controls.forEach((el) => { el.disabled = true; });
  try {
    invalidateImportOptions();
    await switchLanguagePair(nextPair);
    toast(`Switched to ${pairLabel()}`);
  } catch (err) {
    toast(err.message, 'err');
    syncLanguageLabels();
  } finally {
    controls.forEach((el) => { el.disabled = false; });
  }
}

if (pairBase && pairTarget) {
  pairBase.addEventListener('change', () => {
    const prevBase = pairBase.dataset.current || baseCode();
    const nextBase = pairBase.value;
    let nextTarget = pairTarget.value;
    if (nextBase === nextTarget) {
      nextTarget = prevBase;
      pairTarget.value = nextTarget;
    }
    if (nextBase && nextTarget && nextBase !== nextTarget) {
      performPairSwitch(`${nextBase}-${nextTarget}`);
    }
  });
  pairTarget.addEventListener('change', () => {
    const prevTarget = pairTarget.dataset.current || targetCode();
    const nextTarget = pairTarget.value;
    let nextBase = pairBase.value;
    if (nextTarget === nextBase) {
      nextBase = prevTarget;
      pairBase.value = nextBase;
    }
    if (nextBase && nextTarget && nextBase !== nextTarget) {
      performPairSwitch(`${nextBase}-${nextTarget}`);
    }
  });
}

if (pairSwap) {
  pairSwap.addEventListener('click', () => {
    const curBase = pairBase ? pairBase.value : baseCode();
    const curTarget = pairTarget ? pairTarget.value : targetCode();
    if (curBase && curTarget && curBase !== curTarget) {
      performPairSwitch(`${curTarget}-${curBase}`);
    }
  });
}

window.addEventListener('diglota:pair-changed', () => {
  invalidateImportOptions();
  invalidateLibraryCache();
  invalidatePaletteCache();
  syncLanguageLabels();
  renderReaderAids();
  applyPrefs();
  refreshVoices();
  if (location.hash.startsWith('#/read/')) {
    location.hash = '#/library';
  } else {
    route();
  }
});

window.addEventListener('diglota:word-saved', () => invalidatePaletteCache('words'));
window.addEventListener('diglota:library-changed', () => invalidatePaletteCache('lessons'));

$('#reader-back').addEventListener('click', async () => {
  const slug = location.hash.replace('#/read/', '');
  await saveProgress(decodeURIComponent(slug), false);
  location.hash = '#/library';
});

$('#btn-read-aloud').addEventListener('click', toggleReading);

window.addEventListener('beforeunload', () => {
  if (location.hash.startsWith('#/read/')) {
    const slug = decodeURIComponent(location.hash.replace('#/read/', ''));
    const payload = currentReaderProgress(slug);
    if (payload) {
      navigator.sendBeacon?.(`/api/article/${encodeURIComponent(slug)}/progress`,
        new Blob([JSON.stringify(payload)], { type: 'application/json' }));
    }
  }
});

$$('.theme-switch button').forEach((button) =>
  button.addEventListener('click', () => savePref('theme', button.dataset.themeSet)));

installGlobalErrorHandlers('ui');
initSpeech();
initOverlays();
initJobs();
applyPrefs();
refreshDuePill().finally(() => {
  if (statusInfo?.tts) syncTtsConfig(statusInfo.tts);
  syncLanguageLabels();
  renderReaderAids();
  applyPrefs();
  refreshVoices();
  route();
});
setInterval(refreshDuePill, 60000);
loadJobs();
connectJobStream();

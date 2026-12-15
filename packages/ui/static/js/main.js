/**
 * Diglot client entry point: hash router, global keyboard shortcuts, toolbar bindings, and startup.
 */

import { $, $$, escapeHtml, toast } from './lib/dom.js';
import { baseName, dictionaryForm, syncLanguageLabels, targetName } from './lib/language.js';
import {
  applyPrefs,
  prefs,
  refreshDuePill,
  runRouteCleanups,
  savePref,
  switchLanguagePair,
} from './lib/state.js';
import { invalidateImportOptions } from './components/import-controls.js';
import {
  initSpeech,
  reader,
  refreshVoices,
  speak,
  stopReading,
  toggleReading,
} from './lib/speech.js';
import { closeModal, closePopover, initOverlays } from './components/overlays.js';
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
import { viewQuotes } from './views/quotes.js';
import { viewWrite } from './views/write.js';
import { viewStats } from './views/stats.js';
import {
  openDiscover,
  openImport,
  openSettings,
  renderRecommendResult,
} from './modals/modals.js';

// Exposed globally for tools/ui_test.py compatibility.
window.dictionaryForm = dictionaryForm;

async function route() {
  runRouteCleanups();
  if (isPaletteOpen()) closePalette();
  closePopover();
  closeActivity();
  if (!location.hash.startsWith('#/read/')) stopReading();
  window.scrollTo({ top: 0 });
  const hash = location.hash || '#/library';
  const [, path, param] = hash.match(/^#\/([^/]*)\/?(.*)$/) || [, 'library', ''];
  try {
    if (path === 'read' && param) { await viewReader(decodeURIComponent(param)); return; }
    if (path === 'review') { await viewReview(); return; }
    if (path === 'cards') { await viewCards(); return; }
    if (path === 'quotes') { await viewQuotes(); return; }
    if (path === 'write') { await viewWrite(param ? Number(param) : null); return; }
    if (path === 'stats') { await viewStats(); return; }
    await viewLibrary();
  } catch (err) {
    $('#view').innerHTML = `<div class="empty"><h3>Something went wrong</h3><p>${escapeHtml(err.message)}</p></div>`;
  }
}

window.addEventListener('hashchange', route);

onJobUpdate((job, { justSettled }) => {
  if (justSettled && job.status === 'done') {
    if (job.kind === 'import' || job.kind === 'writing') {
      invalidateLibraryCache();
      invalidatePaletteCache();
    }
    if (location.hash === '' || location.hash === '#/library') viewLibrary();
  }
  if (job.kind === 'recommend') renderRecommendResult(job.id);
});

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
    if (!$('#activity').hidden) { closeActivity(); return; }
    if (reader.active || reader.paused) { stopReading(); return; }
  }
  if (typing || isPaletteOpen() || !$('#modal').hidden) return;

  if (event.key === '?' && !event.ctrlKey && !event.metaKey && !event.altKey) {
    event.preventDefault();
    openShortcutsModal();
    return;
  }

  if (location.hash.startsWith('#/review')) {
    if (event.key === ' ') { event.preventDefault(); revealCard(); return; }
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
    if (event.key.toLowerCase() === 'z' && !event.ctrlKey && !event.metaKey && !event.altKey) {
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
      if (selection && selection.toString().trim()) speak(selection.toString().trim());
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

function syncTopbarHeight() {
  const topbar = $('.topbar');
  if (!topbar) return;
  const h = Math.round(topbar.getBoundingClientRect().height);
  if (h > 0) document.documentElement.style.setProperty('--topbar-h', `${h}px`);
}
window.addEventListener('resize', syncTopbarHeight);
if (typeof ResizeObserver !== 'undefined' && $('.topbar')) {
  new ResizeObserver(syncTopbarHeight).observe($('.topbar'));
}
syncTopbarHeight();
$('#font-up').addEventListener('click', () => savePref('size', Math.min(prefs.size + 1, 26)));
$('#font-down').addEventListener('click', () => savePref('size', Math.max(prefs.size - 1, 15)));
$('#btn-import').addEventListener('click', () => openImport());
$('#btn-discover').addEventListener('click', openDiscover);
$('#btn-settings').addEventListener('click', openSettings);

const paletteBtn = $('#btn-palette');
if (paletteBtn) {
  const isMac = /(Mac|iPhone|iPad|iPod)/i.test(navigator.platform || navigator.userAgent || '');
  const kbd = $('#palette-kbd');
  if (kbd) kbd.textContent = isMac ? '⌘K' : 'Ctrl K';
  paletteBtn.title = isMac ? 'Quick switcher (⌘K)' : 'Quick switcher (Ctrl+K)';
  paletteBtn.addEventListener('click', () => openPalette());
}

const pairSwitcher = $('#pair-switcher');
if (pairSwitcher) {
  pairSwitcher.addEventListener('change', async (event) => {
    const nextPair = event.target.value;
    pairSwitcher.disabled = true;
    try {
      invalidateImportOptions();
      await switchLanguagePair(nextPair);
      toast(`Switched to ${targetName()} in ${baseName()}`);
    } catch (err) {
      toast(err.message, 'err');
      syncLanguageLabels();
    } finally {
      pairSwitcher.disabled = false;
    }
  });
}

window.addEventListener('diglota:pair-changed', () => {
  invalidateImportOptions();
  invalidateLibraryCache();
  invalidatePaletteCache();
  syncLanguageLabels();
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
  button.addEventListener('click', () => {
    if (prefs.pageColor) savePref('pageColor', '');
    savePref('theme', button.dataset.themeSet);
  }));

initSpeech();
initOverlays();
initJobs();
applyPrefs();
refreshDuePill().finally(() => {
  syncLanguageLabels();
  refreshVoices();
  route();
});
setInterval(refreshDuePill, 60000);
loadJobs();
connectJobStream();
